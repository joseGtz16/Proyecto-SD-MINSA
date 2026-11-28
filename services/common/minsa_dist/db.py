"""Conexiones a las dos bases de datos de la nube privada.

  DWH (postgres-dw)          modelo estrella; mismas variables que src/03_gold/gold_common.py
  Catálogo (postgres-catalog) metadatos del sistema distribuido: corridas, pasos,
                              outbox, mensajes procesados y log de decisiones 2PC.

Son dos servidores distintos a propósito: el commit atómico entre ambos es el caso
de transacción distribuida que resuelve el coordinador 2PC (two_phase.py).
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Callable

import psycopg2

from .logs import jlog


def dw_params() -> dict:
    return dict(
        host=os.getenv("DW_HOST", "postgres-dw"),
        port=int(os.getenv("DW_PORT", "5432")),
        dbname=os.getenv("DW_NAME", "minsa_dw"),
        user=os.getenv("DW_USER", "minsa"),
        password=os.getenv("DW_PASSWORD", "minsa"),
        sslmode=os.getenv("DW_SSLMODE", "disable"),
        connect_timeout=10,
    )


def catalog_dsn() -> str:
    return os.getenv("CATALOG_DSN", "postgresql://minsa:minsa@postgres-catalog:5432/minsa_catalog")


def _retry(fn: Callable[[], "psycopg2.extensions.connection"], what: str, attempts: int = 30):
    last = None
    for i in range(1, attempts + 1):
        try:
            return fn()
        except psycopg2.OperationalError as exc:
            last = exc
            jlog(f"{what} no disponible, reintentando", level="WARNING", intento=i, error=str(exc))
            time.sleep(2)
    raise RuntimeError(f"No se pudo conectar a {what}: {last}")


def connect_dw(autocommit: bool = False):
    conn = _retry(lambda: psycopg2.connect(**dw_params()), "DWH")
    conn.autocommit = autocommit
    return conn


def connect_catalog(autocommit: bool = False):
    conn = _retry(lambda: psycopg2.connect(catalog_dsn(), connect_timeout=10), "Catálogo")
    conn.autocommit = autocommit
    return conn


def repo_root() -> Path:
    env = os.getenv("REPO_ROOT")
    if env:
        return Path(env)
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "sql").is_dir() and (parent / "src").is_dir():
            return parent
    return Path("/app")


def apply_catalog_schema() -> None:
    """Crea/actualiza el esquema del catálogo (idempotente)."""
    sql = (repo_root() / "sql" / "catalog" / "01_catalog.sql").read_text(encoding="utf-8")
    conn = connect_catalog(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(424242)")      # varias réplicas arrancando a la vez
            try:
                cur.execute(sql)
            finally:
                cur.execute("SELECT pg_advisory_unlock(424242)")
    finally:
        conn.close()
