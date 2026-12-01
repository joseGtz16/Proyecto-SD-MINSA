"""Migracion del esquema del catalogo: aplicar el esquema NUEVO sobre una BD con el esquema ANTERIOR.

`tests/fixtures/catalog_schema_v1.sql` es el esquema tal como estaba en HEAD antes de la fase 2 (sin owner_token,
fence, step_leases, fencing_tokens, ni las columnas nuevas del outbox).
"""
from __future__ import annotations

import uuid
from pathlib import Path

import psycopg2

from minsa_dist import db as mdb

ROOT = Path(__file__).resolve().parents[3]
V1 = (ROOT / "tests" / "fixtures" / "catalog_schema_v1.sql").read_text(encoding="utf-8")


def _reset_y_aplicar_v1():
    """Deja la BD de pruebas (minsa-audit, aislada) solo con el esquema anterior."""
    conn = mdb.connect_catalog(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(424242)")
            cur.execute("DROP SCHEMA public CASCADE")
            cur.execute("CREATE SCHEMA public")
            cur.execute(V1)
            cur.execute("SELECT pg_advisory_unlock(424242)")
    finally:
        conn.close()


def _columnas(cur, tabla):
    cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s", (tabla,))
    return {r[0] for r in cur.fetchall()}


def test_migrar_sobre_el_esquema_anterior_conserva_los_datos_y_anade_lo_nuevo():
    _reset_y_aplicar_v1()
    rid, evid = str(uuid.uuid4()), str(uuid.uuid4())
    conn = mdb.connect_catalog(autocommit=True)
    try:
        with conn.cursor() as cur:
            assert "owner_token" not in _columnas(cur, "pipeline_steps"), "el punto de partida debe ser el esquema viejo"
            cur.execute("INSERT INTO pipeline_runs (run_id, sources) VALUES (%s, %s)", (rid, ["sien_his"]))
            cur.execute("INSERT INTO pipeline_steps (run_id, step, status, worker, attempts) VALUES (%s, 'bronze.sien_his', 'running', 'w-viejo', 2)", (rid,))
            cur.execute("INSERT INTO outbox (event_id, exchange, routing_key, body) VALUES (%s, 'minsa.events', 'x.y', '{}')", (evid,))

        mdb.apply_catalog_schema()                                       # el esquema NUEVO sobre datos existentes

        with conn.cursor() as cur:
            assert {"owner_token", "fence"} <= _columnas(cur, "pipeline_steps")
            assert {"attempts", "last_error", "dead_at", "resolution"} <= _columnas(cur, "outbox")
            assert "idempotency_key" in _columnas(cur, "pipeline_runs")
            assert _columnas(cur, "step_leases") and _columnas(cur, "fencing_tokens")
            cur.execute("SELECT worker, attempts, owner_token, fence FROM pipeline_steps WHERE run_id = %s", (rid,))
            assert cur.fetchone() == ("w-viejo", 2, None, 0), "los datos previos se conservan; lo nuevo toma sus valores por defecto"
            cur.execute("SELECT attempts, dead_at FROM outbox WHERE event_id = %s", (evid,))
            assert cur.fetchone() == (0, None)
    finally:
        conn.close()


def test_un_paso_running_de_antes_de_la_migracion_se_puede_reclamar():
    """Un paso `running` sin fila de lease (creado antes de la migracion) no debe quedar bloqueado para siempre."""
    from minsa_dist import pipeline
    rid = str(uuid.uuid4())
    conn = mdb.connect_catalog(autocommit=True)
    try:
        mdb.apply_catalog_schema()
        with conn.cursor() as cur:
            cur.execute("INSERT INTO pipeline_runs (run_id, sources) VALUES (%s, %s)", (rid, ["sien_his"]))
            cur.execute("INSERT INTO pipeline_steps (run_id, step, status, worker, attempts) VALUES (%s, 'bronze.sien_his', 'running', 'w-viejo', 1)", (rid,))
        estado, ctx = pipeline.claim_step(rid, "bronze.sien_his", "w-nuevo", "prueba")
        assert estado == "STARTED" and ctx.fence == 1
        from minsa_dist.leases import get_keeper
        get_keeper().unregister(ctx)
    finally:
        conn.close()


def test_aplicar_el_esquema_dos_veces_es_inocuo():
    mdb.apply_catalog_schema()
    mdb.apply_catalog_schema()
    conn = psycopg2.connect(mdb.catalog_dsn(), connect_timeout=5)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM information_schema.tables WHERE table_name IN "
                        "('step_leases', 'fencing_tokens', 'pipeline_steps', 'outbox')")
            assert cur.fetchone()[0] == 4
    finally:
        conn.close()
