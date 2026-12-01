"""Utilidades compartidas por las pruebas de integracion contra PostgreSQL.

Van en un modulo PROPIO (no en conftest.py): con varios conftest.py del mismo nombre, `from conftest import ...`
puede resolver al equivocado.
"""
from __future__ import annotations

STEP = "bronze.sien_his"


def expirar_lease(catalog, run_id: str, step: str = STEP) -> None:
    """Simula que el dueño murio: el lease queda vencido."""
    with catalog.cursor() as cur:
        cur.execute("UPDATE step_leases SET lease_expires_at = now() - interval '1 second' "
                    "WHERE run_id = %s AND step = %s", (run_id, step))


def estado_paso(catalog, run_id: str, step: str = STEP) -> dict:
    with catalog.cursor() as cur:
        cur.execute("SELECT status, worker, attempts, owner_token::text, fence FROM pipeline_steps "
                    "WHERE run_id = %s AND step = %s", (run_id, step))
        s, w, a, o, f = cur.fetchone()
    return {"status": s, "worker": w, "attempts": a, "owner": o, "fence": f}
