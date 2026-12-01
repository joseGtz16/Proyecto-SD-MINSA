"""Tokens de cercado: PostgreSQL como autoridad y validacion en el recurso (DWH), con concurrencia REAL."""
from __future__ import annotations

import threading
import time

import fakeredis
import pytest

from minsa_dist import db as mdb
from minsa_dist.ddl import redshift_to_postgres
from minsa_dist.fencing import StaleLockError, assert_fence
from minsa_dist.locks import DistributedLock, issue_fencing_token

RECURSO = "dw:dimensions"


def _restablecer_fila(dw, token: int = 0) -> None:
    with dw.cursor() as cur:
        cur.execute("UPDATE dw_fencing SET token = %s WHERE resource = %s", (token, RECURSO))
    dw.commit()


# ── autoridad de tokens (catalogo) ───────────────────────────────────────────

def test_50_hilos_piden_token_y_son_unicos_y_consecutivos(catalog_schema, nombre_recurso):
    """Una sola sentencia atomica: la PK arbitra la creacion inicial y el UPDATE incrementa bajo bloqueo de fila."""
    tokens, errores = [], []

    def pedir():
        try:
            tokens.append(issue_fencing_token(nombre_recurso))
        except Exception as exc:  # noqa: BLE001 -- se recoge para fallar con detalle
            errores.append(exc)

    hilos = [threading.Thread(target=pedir) for _ in range(50)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    assert not errores, errores
    assert sorted(tokens) == list(range(1, 51)), "sin huecos, sin duplicados, sin carrera de creacion inicial"


def test_los_recursos_tienen_contadores_independientes(catalog_schema, nombre_recurso):
    assert issue_fencing_token(nombre_recurso) == 1
    assert issue_fencing_token(nombre_recurso) == 2
    assert issue_fencing_token(nombre_recurso + ":otro") == 1


def test_el_token_no_retrocede_aunque_redis_pierda_todo(catalog_schema, nombre_recurso):
    """Con la autoridad en PostgreSQL, vaciar Redis no reinicia el contador (con INCR en Redis, si)."""
    redis_falso = fakeredis.FakeRedis(decode_responses=True)
    a = DistributedLock(redis_falso, nombre_recurso, ttl_ms=5000, owner="a")
    a.acquire(timeout_s=1)
    redis_falso.flushall()
    b = DistributedLock(redis_falso, nombre_recurso, ttl_ms=5000, owner="b")
    b.acquire(timeout_s=1)
    assert b.fencing_token > a.fencing_token
    a._stop_renew.set()
    b.release()


# ── validacion en el recurso (DWH) ───────────────────────────────────────────

def test_la_fila_de_cercado_se_siembra_en_el_ddl_y_es_idempotente(dw, dw_schema):
    sql = (mdb.repo_root() / "sql" / "ddl" / "06_dw_fencing.sql").read_text(encoding="utf-8")
    with dw.cursor() as cur:
        cur.execute(redshift_to_postgres(sql))                          # segunda aplicacion
        cur.execute("SELECT count(*) FROM dw_fencing WHERE resource = %s", (RECURSO,))
        assert cur.fetchone()[0] == 1, "no hay creacion en tiempo de ejecucion ni duplicados al reaplicar el DDL"
    dw.commit()


def test_el_token_obsoleto_es_rechazado_y_el_vigente_pasa(dw):
    _restablecer_fila(dw, 0)
    with dw.cursor() as cur:
        assert_fence(cur, RECURSO, 10)
    dw.commit()
    with dw.cursor() as cur:
        with pytest.raises(StaleLockError, match="obsoleto"):
            assert_fence(cur, RECURSO, 9)
    dw.rollback()
    with dw.cursor() as cur:
        assert_fence(cur, RECURSO, 10)                                  # el mismo titular puede repetir la comprobacion
        assert_fence(cur, RECURSO, 11)
    dw.commit()


def test_sin_fila_de_cercado_se_falla_cerrado(dw):
    with dw.cursor() as cur:
        with pytest.raises(StaleLockError, match="no esta inicializado"):
            assert_fence(cur, "recurso-inexistente", 1)


def test_el_titular_obsoleto_es_rechazado_aunque_siga_vivo_y_llegue_tarde(dw):
    """Escenario del lock perdido: A (token 5) se pausa; B (token 6) escribe y confirma; A despierta y escribe."""
    _restablecer_fila(dw, 0)
    resultado = {}

    def titular(nombre, token, pausa_antes, pausa_dentro):
        conn = mdb.connect_dw(autocommit=False)
        try:
            time.sleep(pausa_antes)
            with conn.cursor() as cur:
                assert_fence(cur, RECURSO, token)
                time.sleep(pausa_dentro)
            conn.commit()
            resultado[nombre] = "escribio"
        except StaleLockError:
            conn.rollback()
            resultado[nombre] = "rechazado"
        finally:
            conn.close()

    a = threading.Thread(target=titular, args=("A", 5, 0.6, 0))        # A llega TARDE
    b = threading.Thread(target=titular, args=("B", 6, 0, 0.1))
    for h in (a, b):
        h.start()
    for h in (a, b):
        h.join()
    assert resultado == {"A": "rechazado", "B": "escribio"}


def test_dos_titulares_simultaneos_se_serializan(dw):
    """El UPDATE toma el bloqueo de la fila hasta el commit: el de token menor espera y luego es rechazado."""
    _restablecer_fila(dw, 0)
    orden = []

    def titular(nombre, token, retraso):
        time.sleep(retraso)
        conn = mdb.connect_dw(autocommit=False)
        try:
            with conn.cursor() as cur:
                assert_fence(cur, RECURSO, token)
                orden.append(f"{nombre}:dentro")
                time.sleep(0.4)
            conn.commit()
            orden.append(f"{nombre}:commit")
        except StaleLockError:
            conn.rollback()
            orden.append(f"{nombre}:rechazado")
        finally:
            conn.close()

    alto = threading.Thread(target=titular, args=("alto", 8, 0))
    bajo = threading.Thread(target=titular, args=("bajo", 7, 0.15))   # entra mientras 'alto' retiene la fila
    for h in (alto, bajo):
        h.start()
    for h in (alto, bajo):
        h.join()
    assert orden == ["alto:dentro", "alto:commit", "bajo:rechazado"]
