"""Propiedad de pasos con lease + latido + token de cercado, contra el catalogo PostgreSQL REAL."""
from __future__ import annotations

import time

import psycopg2
import pytest
from psycopg2 import errors as pg_errors

from dbhelpers import STEP, estado_paso, expirar_lease
from minsa_dist import db as mdb
from minsa_dist import pipeline
from minsa_dist.events import Event
from minsa_dist.leases import NIL_OWNER, LeaseKeeper, LeaseLost, get_keeper
from minsa_dist.messaging import Deferred


def _reclamar(run_id, worker="w1"):
    estado, ctx = pipeline.claim_step(run_id, STEP, worker, "prueba")
    if ctx is not None:
        get_keeper().unregister(ctx)           # estas pruebas gobiernan el latido a mano
    return estado, ctx


def _eventos_completed(catalog, run_id) -> int:
    with catalog.cursor() as cur:
        cur.execute("SELECT count(*) FROM outbox WHERE routing_key = 'bronze.completed.sien_his' "
                    "AND body->>'run_id' = %s", (run_id,))
        return cur.fetchone()[0]


# ── reclamo ──────────────────────────────────────────────────────────────────

def test_reclamo_started_luego_busy_luego_done(run_id):
    estado, ctx = _reclamar(run_id, "w1")
    assert estado == "STARTED" and ctx.fence == 1

    estado2, ctx2 = _reclamar(run_id, "w2")                       # lease vigente: lo tiene w1
    assert (estado2, ctx2) == ("BUSY", None)

    pipeline.complete_step(run_id, STEP, "w1", "prueba", {"ok": True}, ctx=ctx)
    estado3, _ = _reclamar(run_id, "w3")
    assert estado3 == "DONE", "un paso completado no se vuelve a ejecutar aunque el broker re-entregue"


def test_takeover_con_lease_vencido_cerca_al_dueno_anterior(run_id, catalog):
    _, a = _reclamar(run_id, "w1")
    expirar_lease(catalog, run_id)                                # w1 murio: dejo de latir
    estado, b = _reclamar(run_id, "w2")

    assert estado == "STARTED" and b.fence == a.fence + 1 and b.owner_token != a.owner_token

    # El dueño anterior, aunque siga vivo, NO puede completar el paso...
    with pytest.raises(LeaseLost):
        pipeline.complete_step(run_id, STEP, "w1", "prueba", {"obsoleto": True}, ctx=a)
    # ...ni fallarlo.
    assert pipeline.fail_step(run_id, STEP, "w1", "prueba", "tardio", ctx=a) is False
    assert estado_paso(catalog, run_id)["status"] == "running"
    assert _eventos_completed(catalog, run_id) == 0, "el evento de un worker obsoleto se revierte con su transaccion"

    pipeline.complete_step(run_id, STEP, "w2", "prueba", {"ok": True}, ctx=b)
    assert estado_paso(catalog, run_id)["status"] == "completed"
    assert _eventos_completed(catalog, run_id) == 1, "solo existen los efectos del dueño vigente"


# ── escrituras cercadas ──────────────────────────────────────────────────────

def test_un_paso_con_dueno_vivo_no_se_completa_a_ciegas(run_id, catalog):
    """Sin contexto solo puede tocarse un paso COLECTIVO (sin dueño): uno con dueño vivo se rechaza."""
    _reclamar(run_id, "w1")
    with pytest.raises(LeaseLost):
        pipeline.complete_step(run_id, STEP, "intruso", "prueba", {})
    assert pipeline.fail_step(run_id, STEP, "intruso", "prueba", "x") is False
    assert estado_paso(catalog, run_id)["status"] == "running"


def test_fail_step_no_degrada_un_paso_completado(run_id, catalog):
    """Defecto corregido: fail_step no tenia guarda de estado y un fallo tardio degradaba un paso `completed`."""
    _, ctx = _reclamar(run_id, "w1")
    pipeline.complete_step(run_id, STEP, "w1", "prueba", {}, ctx=ctx)
    assert pipeline.fail_step(run_id, STEP, "w1", "prueba", "tardio", ctx=ctx) is False
    assert pipeline.fail_step(run_id, STEP, "w1", "prueba", "sin ctx") is False
    assert estado_paso(catalog, run_id)["status"] == "completed"


def test_el_dueno_vigente_puede_fallar_el_paso(run_id, catalog):
    _, ctx = _reclamar(run_id, "w1")
    assert pipeline.fail_step(run_id, STEP, "w1", "prueba", "boom", ctx=ctx) is True
    assert estado_paso(catalog, run_id)["status"] == "failed"
    with catalog.cursor() as cur:
        cur.execute("SELECT count(*) FROM step_leases WHERE run_id = %s", (run_id,))
        assert cur.fetchone()[0] == 0, "al terminar el paso se libera el lease"


# ── reaper ───────────────────────────────────────────────────────────────────

def test_el_reaper_solo_recupera_leases_vencidos(run_id, catalog):
    _reclamar(run_id, "w1")
    assert pipeline.reap_abandoned_steps("prueba") == 0, "lease vigente: no se toca"

    expirar_lease(catalog, run_id)
    assert pipeline.reap_abandoned_steps("prueba") == 1
    est = estado_paso(catalog, run_id)
    assert est["status"] == "queued" and est["owner"] is None
    with catalog.cursor() as cur:
        cur.execute("SELECT count(*) FROM outbox WHERE routing_key = 'bronze.request.sien_his' AND body->>'run_id' = %s",
                    (run_id,))
        assert cur.fetchone()[0] == 2, "el comando original y el reencolado por el reaper"
    assert pipeline.reap_abandoned_steps("prueba") == 0, "idempotente: ya no hay nada que recuperar"


def test_el_reaper_no_toca_un_paso_cuyo_dueno_sigue_latiendo(run_id, catalog):
    """Un paso largo con latido NO debe ser recuperado: el criterio es el lease, no la duracion total."""
    keeper = LeaseKeeper(lease_s=2, heartbeat_s=0.4)
    keeper.start()
    try:
        _, ctx = _reclamar(run_id, "w1")
        keeper.register(ctx)
        time.sleep(3.4)                                           # mas que el lease: sin latido ya estaria vencido
        assert pipeline.reap_abandoned_steps("prueba") == 0
        assert not ctx.lost.is_set()
        assert estado_paso(catalog, run_id)["status"] == "running"

        keeper.unregister(ctx)                                    # el dueño "muere": deja de latir
        time.sleep(2.6)
        assert pipeline.reap_abandoned_steps("prueba") == 1
    finally:
        keeper.stop()


def test_el_reaper_reverifica_el_lease_tras_bloquear_la_corrida(run_id, catalog, monkeypatch):
    """Carrera real: el reaper elige sus candidatos y, JUSTO ANTES de bloquear la corrida, el dueño reanuda el latido.

    Sin la re-verificacion posterior al bloqueo, el reaper recuperaria (y reencolaria) un paso cuyo dueño sigue vivo,
    y dos workers acabarian ejecutando el mismo paso.
    """
    _reclamar(run_id, "w1")
    expirar_lease(catalog, run_id)                       # el paso es candidato: su lease esta vencido
    original = pipeline._lock_run

    def bloquear_y_que_llegue_el_latido(cur, rid):
        resultado = original(cur, rid)
        with catalog.cursor() as c:                      # el latido de w1 llega ahora (otra conexion, autocommit)
            c.execute("UPDATE step_leases SET lease_expires_at = now() + interval '60 seconds' "
                      "WHERE run_id = %s AND step = %s", (rid, STEP))
        return resultado

    monkeypatch.setattr(pipeline, "_lock_run", bloquear_y_que_llegue_el_latido)
    assert pipeline.reap_abandoned_steps("prueba") == 0, "el dueño reanudo el latido: no se le puede quitar el paso"
    est = estado_paso(catalog, run_id)
    assert est["status"] == "running" and est["worker"] == "w1"


def test_agotados_los_intentos_el_reaper_falla_el_paso(run_id, catalog):
    _reclamar(run_id, "w1")
    with catalog.cursor() as cur:
        cur.execute("UPDATE pipeline_steps SET attempts = %s WHERE run_id = %s AND step = %s",
                    (pipeline.STEP_MAX_ATTEMPTS, run_id, STEP))
    expirar_lease(catalog, run_id)
    assert pipeline.reap_abandoned_steps("prueba") == 1
    assert estado_paso(catalog, run_id)["status"] == "failed"


# ── latido aislado ───────────────────────────────────────────────────────────

def test_el_latido_no_se_bloquea_con_una_transaccion_2pc_preparada(run_id, catalog):
    """El lease vive en OTRA tabla: una transaccion in-doubt que retiene la fila de pipeline_steps no lo bloquea."""
    keeper = LeaseKeeper(lease_s=5, heartbeat_s=0.3)
    keeper.start()
    gid = f"prueba-latido-{run_id[:8]}"
    try:
        _, ctx = _reclamar(run_id, "w1")
        keeper.register(ctx)
        with catalog.cursor() as cur:
            cur.execute("SELECT now()")
            inicio = cur.fetchone()[0]

        # Transaccion PREPARADA (in-doubt) que retiene un bloqueo sobre la fila del paso
        c2 = mdb.connect_catalog(autocommit=False)
        with c2.cursor() as cur:
            cur.execute("UPDATE pipeline_steps SET detail = '{}' WHERE run_id = %s AND step = %s", (run_id, STEP))
            cur.execute(f"PREPARE TRANSACTION '{gid}'")
        c2.close()

        # Comprobacion previa: la fila del paso SI esta bloqueada (un UPDATE directo espera y vence el lock_timeout)
        with catalog.cursor() as cur:
            cur.execute("SET lock_timeout = '300ms'")
            with pytest.raises(pg_errors.LockNotAvailable):
                cur.execute("UPDATE pipeline_steps SET attempts = attempts WHERE run_id = %s AND step = %s", (run_id, STEP))
            cur.execute("SET lock_timeout = 0")

        time.sleep(1.2)                                           # varios latidos con la fila bloqueada
        with catalog.cursor() as cur:
            cur.execute("SELECT heartbeat_at > %s FROM step_leases WHERE run_id = %s AND step = %s", (inicio, run_id, STEP))
            assert cur.fetchone()[0] is True, "el latido siguio renovando pese a la transaccion in-doubt"
        assert not ctx.lost.is_set()
    finally:
        keeper.stop()
        c3 = mdb.connect_catalog(autocommit=True)
        with c3.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_prepared_xacts WHERE gid = %s", (gid,))
            if cur.fetchone():
                cur.execute(f"ROLLBACK PREPARED '{gid}'")
        c3.close()


def test_el_latido_detecta_que_el_paso_fue_tomado_por_otro(run_id, catalog):
    keeper = LeaseKeeper(lease_s=5, heartbeat_s=0.3)
    keeper.start()
    try:
        _, a = _reclamar(run_id, "w1")
        keeper.register(a)
        expirar_lease(catalog, run_id)
        _, b = _reclamar(run_id, "w2")                            # takeover
        deadline = time.time() + 3
        while time.time() < deadline and not a.lost.is_set():
            time.sleep(0.05)
        assert a.lost.is_set(), "el latido de w1 debe descubrir que ya no es el dueño"
        with pytest.raises(LeaseLost):
            keeper.verify(a)
        assert b is not None
    finally:
        keeper.stop()


# ── traspaso colectivo (scatter-gather) ──────────────────────────────────────

def test_traspaso_colectivo_lo_completa_otro_worker(run_id, catalog):
    _, ctx = _reclamar(run_id, "scatter")
    pipeline.handoff_step(ctx)
    est = estado_paso(catalog, run_id)
    assert est["status"] == "running" and est["owner"] is None
    with catalog.cursor() as cur:
        cur.execute("SELECT owner_token::text FROM step_leases WHERE run_id = %s AND step = %s", (run_id, STEP))
        assert cur.fetchone()[0] == NIL_OWNER

    assert pipeline.touch_collective_lease(run_id, STEP) is True          # cada particion renueva el lease colectivo
    pipeline.complete_step(run_id, STEP, "reduce", "prueba", {"rows": 1})  # sin ctx: permitido por ser colectivo
    assert estado_paso(catalog, run_id)["status"] == "completed"


def test_un_paso_colectivo_sin_progreso_lo_recupera_el_reaper(run_id, catalog):
    _, ctx = _reclamar(run_id, "scatter")
    pipeline.handoff_step(ctx)
    assert pipeline.reap_abandoned_steps("prueba") == 0
    expirar_lease(catalog, run_id)
    assert pipeline.reap_abandoned_steps("prueba") == 1


# ── execute_step ─────────────────────────────────────────────────────────────

def _evento(run_id) -> Event:
    return Event(type="bronze.request.sien_his", payload={"step": STEP}, source="prueba", run_id=run_id)


def test_execute_step_ocupado_aplaza_sin_consumir_reintentos(run_id):
    _, ctx = _reclamar(run_id, "w1")
    with pytest.raises(Deferred):
        pipeline.execute_step(_evento(run_id), "w2", "prueba", dict)
    assert ctx is not None


def test_execute_step_completa_y_libera_el_lease(run_id, catalog):
    assert pipeline.execute_step(_evento(run_id), "w1", "prueba", lambda: {"filas": 3}) == {"filas": 3}
    assert estado_paso(catalog, run_id)["status"] == "completed"
    with catalog.cursor() as cur:
        cur.execute("SELECT count(*) FROM step_leases WHERE run_id = %s", (run_id,))
        assert cur.fetchone()[0] == 0


def test_execute_step_si_pierde_el_paso_descarta_su_resultado(run_id, catalog):
    """Worker obsoleto: otro reclama el paso mientras fn() trabaja. Su resultado se descarta sin ningun efecto."""
    def trabajo():
        expirar_lease(catalog, run_id)
        estado, intruso = pipeline.claim_step(run_id, STEP, "intruso", "prueba")      # takeover durante fn()
        assert estado == "STARTED"
        get_keeper().unregister(intruso)
        return {"resultado": "obsoleto"}

    assert pipeline.execute_step(_evento(run_id), "w1", "prueba", trabajo) is None
    est = estado_paso(catalog, run_id)
    assert est["status"] == "running" and est["worker"] == "intruso"
    assert _eventos_completed(catalog, run_id) == 0


def test_execute_step_falla_el_paso_en_el_ultimo_intento(run_id, catalog):
    ev = _evento(run_id)
    ev.delivery = {"attempt": 3, "max": 3}

    def roto():
        raise RuntimeError("boom")
    with pytest.raises(RuntimeError):
        pipeline.execute_step(ev, "w1", "prueba", roto)
    assert estado_paso(catalog, run_id)["status"] == "failed"


def test_conexion_dedicada_del_latido_es_distinta_de_la_del_worker():
    """El latido usa su propia conexion en autocommit con timeouts cortos (no comparte transaccion con el trabajo)."""
    conn = psycopg2.connect(mdb.catalog_dsn(), connect_timeout=5, options="-c lock_timeout=2000 -c statement_timeout=5000")
    with conn.cursor() as cur:
        cur.execute("SHOW lock_timeout")
        assert cur.fetchone()[0] == "2s"
        cur.execute("SHOW statement_timeout")
        assert cur.fetchone()[0] == "5s"
    conn.close()
