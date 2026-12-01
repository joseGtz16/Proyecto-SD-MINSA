"""Fixtures de las pruebas de integracion contra PostgreSQL REAL (catalogo y DWH).

Se ejecutan dentro de la red del proyecto aislado `minsa-audit` (ver tests/compose.audit.yaml y
`scripts/validate.py integration`). Si las bases no estan alcanzables, las pruebas se SALTAN: no fallan.
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path

import psycopg2
import pytest

from minsa_dist import db as mdb
from minsa_dist.ddl import redshift_to_postgres

ROOT = Path(__file__).resolve().parents[3]


def _alcanzable(connect) -> bool:
    try:
        connect().close()
        return True
    except Exception:  # noqa: BLE001 -- cualquier fallo de conexion = no hay BD: se salta
        return False


def pytest_collection_modifyitems(config, items):
    """Salta TODO este directorio salvo que se ejecute en el arnés AISLADO.

    Estas pruebas reinician filas de cercado y una hace DROP SCHEMA del catalogo: contra tu stack real serian
    DESTRUCTIVAS. Por eso exigen MINSA_AUDIT_ISOLATED=1, que solo fija `scripts/validate.py integration` al
    ejecutarse dentro del proyecto `minsa-audit` (volumenes propios, sin puertos publicados).
    """
    if os.environ.get("MINSA_AUDIT_ISOLATED") == "1" and \
            _alcanzable(lambda: psycopg2.connect(mdb.catalog_dsn(), connect_timeout=2)) and \
            _alcanzable(lambda: psycopg2.connect(**mdb.dw_params())):
        return
    skip = pytest.mark.skip(reason="solo en el arnes aislado: usa `scripts/validate.py integration` "
                                   "(exige MINSA_AUDIT_ISOLATED=1 y PostgreSQL alcanzable; es destructivo)")
    for item in items:
        if "tests/integration/db" in str(item.fspath).replace("\\", "/"):
            item.add_marker(skip)


@pytest.fixture(scope="session")
def catalog_schema():
    mdb.apply_catalog_schema()


@pytest.fixture()
def catalog(catalog_schema):
    conn = mdb.connect_catalog(autocommit=True)
    yield conn
    conn.close()


@pytest.fixture(scope="session")
def dw_schema():
    """Aplica el DDL de cercado del DWH traducido a PostgreSQL (igual que gold-loader.apply_dw_schema)."""
    sql = (ROOT / "sql" / "ddl" / "06_dw_fencing.sql").read_text(encoding="utf-8")
    conn = mdb.connect_dw(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute(redshift_to_postgres(sql))
    finally:
        conn.close()


@pytest.fixture()
def dw(dw_schema):
    conn = mdb.connect_dw(autocommit=False)
    yield conn
    conn.rollback()
    conn.close()


@pytest.fixture()
def run_id(catalog_schema) -> str:
    """Una corrida real (solo Bronze sien_his) con su paso `bronze.sien_his` en cola."""
    from minsa_dist import pipeline
    rid = pipeline.create_run(["sien_his"], sample=True, with_ml=False, requested_by="prueba-integracion")
    yield rid
    conn = mdb.connect_catalog(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM step_leases WHERE run_id = %s", (rid,))
            cur.execute("DELETE FROM pipeline_runs WHERE run_id = %s", (rid,))      # pipeline_steps cae en cascada
    finally:
        conn.close()


@pytest.fixture()
def nombre_recurso() -> str:
    return f"prueba:{uuid.uuid4()}"
