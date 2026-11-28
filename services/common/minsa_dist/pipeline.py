"""Grafo de dependencias del pipeline y avance coreografiado (saga) por eventos.

No hay un orquestador central: cada worker, al terminar su paso, registra el nuevo
estado en el catálogo y en la MISMA transacción calcula qué pasos quedaron listos
y encola sus comandos en el outbox. El relay los publica en RabbitMQ y el servicio
de la capa correspondiente (competing consumers) los ejecuta.

Concurrencia: dos pasos que terminan a la vez (p.ej. silver.his y silver.reni, de
los que depende gold.star) podrían NO ver cada uno el commit del otro y ninguno
encolaría gold.star ("despertar perdido"). Se evita serializando el avance de una
corrida con SELECT ... FOR UPDATE sobre su fila en pipeline_runs.

Exactamente-una-vez lógico: el comando de un paso se encola solo si la fila del paso
se inserta (INSERT ... ON CONFLICT DO NOTHING RETURNING), y un paso "completed" no
se vuelve a ejecutar aunque el broker re-entregue el comando (at-least-once).
"""
from __future__ import annotations

import uuid
from typing import Callable, Dict, Iterable, List, Optional, Set

from psycopg2.extras import Json

from .db import connect_catalog
from .events import Event
from .logs import jlog
from .messaging import PermanentError
from .outbox import enqueue, enqueue_command

SOURCES = ("sien_his", "renipress", "digemid", "cie10")

# paso -> dependencias
GRAPH: Dict[str, List[str]] = {
    "bronze.sien_his": [],
    "bronze.renipress": [],
    "bronze.digemid": [],
    "bronze.cie10": [],
    "silver.his": ["bronze.sien_his"],
    "silver.dci": ["bronze.sien_his"],
    "silver.reni": ["bronze.renipress"],
    "silver.digemid": ["bronze.digemid"],
    "silver.digemid_detalle": ["bronze.digemid"],
    "gold.star": ["silver.his", "silver.reni"],
    "gold.dci": ["silver.dci", "silver.reni", "gold.star"],
    "gold.digemid": ["silver.digemid", "silver.reni", "gold.star"],
    "gold.digemid_detalle": ["silver.digemid_detalle", "gold.star"],
    "ml.anemia": ["silver.his"],
    "ml.digemid": ["silver.digemid_detalle"],
    "gold.ml_results": ["ml.anemia", "ml.digemid", "gold.star"],
}
ML_STEPS = {"ml.anemia", "ml.digemid", "gold.ml_results"}
TERMINAL = {"completed", "failed", "skipped"}


def layer_of(step: str) -> str:
    return step.split(".", 1)[0]


def name_of(step: str) -> str:
    return step.split(".", 1)[1]


def expected_steps(sources: Iterable[str], with_ml: bool) -> List[str]:
    """Cierre del grafo: pasos alcanzables desde las fuentes pedidas (orden topológico)."""
    expected: List[str] = [f"bronze.{s}" for s in sources if f"bronze.{s}" in GRAPH]
    chosen: Set[str] = set(expected)
    changed = True
    while changed:
        changed = False
        for step, deps in GRAPH.items():
            if step in chosen or not deps:
                continue
            if step in ML_STEPS and not with_ml:
                continue
            if all(d in chosen for d in deps):
                chosen.add(step)
                expected.append(step)
                changed = True
    return expected


# ── Operaciones sobre el catálogo ─────────────────────────────────────────────

def _lock_run(cur, run_id: str) -> Optional[dict]:
    cur.execute("SELECT run_id, status, sources, sample_mode, with_ml, fail_point "
                "FROM pipeline_runs WHERE run_id = %s FOR UPDATE", (run_id,))
    row = cur.fetchone()
    if not row:
        return None
    return dict(zip(("run_id", "status", "sources", "sample_mode", "with_ml", "fail_point"), row))


def _statuses(cur, run_id: str) -> Dict[str, str]:
    cur.execute("SELECT step, status FROM pipeline_steps WHERE run_id = %s", (run_id,))
    return dict(cur.fetchall())


def _status_event(run_id: str, step: str, status: str, source: str,
                  worker: Optional[str] = None, detail: Optional[dict] = None) -> Event:
    return Event(type=f"{layer_of(step)}.{status}.{name_of(step)}",
                 payload={"step": step, "status": status, "worker": worker, "detail": detail},
                 source=source, run_id=run_id, correlation_id=run_id)


def create_run(sources: List[str], sample: bool, with_ml: bool, requested_by: str,
               fail_point: Optional[str] = None, source: str = "api-service") -> str:
    """Crea la corrida y encola los comandos Bronze (todo en una transacción local)."""
    run_id = str(uuid.uuid4())
    conn = connect_catalog()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO pipeline_runs (run_id, sources, sample_mode, with_ml, fail_point, requested_by) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (run_id, list(sources), sample, with_ml, fail_point, requested_by))
            enqueue(cur, Event(type="pipeline.run.requested",
                               payload={"status": "requested", "sources": list(sources)},
                               source=source, run_id=run_id, correlation_id=run_id))
            advance(cur, run_id, source)
        conn.commit()
    finally:
        conn.close()
    return run_id


def advance(cur, run_id: str, source: str) -> List[str]:
    """Encola los pasos listos, propaga 'skipped' y cierra la corrida si terminó.

    Debe llamarse dentro de una transacción que ya tenga (o tomará aquí) el lock de la corrida.
    """
    run = _lock_run(cur, run_id)
    if run is None:
        return []
    expected = expected_steps(run["sources"], run["with_ml"])
    statuses = _statuses(cur, run_id)
    queued: List[str] = []

    changed = True
    while changed:                      # cascada de 'skipped' hasta punto fijo
        changed = False
        for step in expected:
            if step in statuses:
                continue
            deps = GRAPH[step]
            if any(statuses.get(d) in ("failed", "skipped") for d in deps):
                cur.execute("INSERT INTO pipeline_steps (run_id, step, status, finished_at) "
                            "VALUES (%s, %s, 'skipped', now()) ON CONFLICT DO NOTHING RETURNING step",
                            (run_id, step))
                if cur.fetchone():
                    statuses[step] = "skipped"
                    enqueue(cur, _status_event(run_id, step, "skipped", source))
                    changed = True

    for step in expected:
        if step in statuses:
            continue
        if all(statuses.get(d) == "completed" for d in GRAPH[step]):
            cur.execute("INSERT INTO pipeline_steps (run_id, step, status) VALUES (%s, %s, 'queued') "
                        "ON CONFLICT DO NOTHING RETURNING step", (run_id, step))
            if cur.fetchone():
                statuses[step] = "queued"
                queued.append(step)
                payload = {"step": step, "sample": run["sample_mode"]}
                if layer_of(step) == "gold":
                    payload["fail_point"] = run["fail_point"]
                enqueue_command(cur, Event(type=f"{layer_of(step)}.request.{name_of(step)}",
                                           payload=payload, source=source,
                                           run_id=run_id, correlation_id=run_id))

    if run["status"] == "running" and all(statuses.get(s) in TERMINAL for s in expected):
        final = "completed" if all(statuses[s] == "completed" for s in expected) else "partial"
        cur.execute("UPDATE pipeline_runs SET status = %s, finished_at = now() "
                    "WHERE run_id = %s AND status = 'running'", (final, run_id))
        enqueue(cur, Event(type=f"pipeline.run.{final}",
                           payload={"status": final, "steps": statuses},
                           source=source, run_id=run_id, correlation_id=run_id))
        jlog("Corrida finalizada", source=source, run_id=run_id, status=final)
    return queued


def start_step(run_id: str, step: str, worker: str, source: str) -> bool:
    """queued|failed|running -> running. False si el paso ya estaba completado (re-entrega)."""
    conn = connect_catalog()
    try:
        with conn.cursor() as cur:
            _lock_run(cur, run_id)
            cur.execute("SELECT status FROM pipeline_steps WHERE run_id = %s AND step = %s",
                        (run_id, step))
            row = cur.fetchone()
            if row and row[0] in ("completed", "skipped"):
                conn.rollback()
                return False
            cur.execute(
                "INSERT INTO pipeline_steps (run_id, step, status, worker, attempts, started_at) "
                "VALUES (%s, %s, 'running', %s, 1, now()) "
                "ON CONFLICT (run_id, step) DO UPDATE SET status = 'running', worker = EXCLUDED.worker, "
                "attempts = pipeline_steps.attempts + 1, started_at = now()",
                (run_id, step, worker))
            enqueue(cur, _status_event(run_id, step, "started", source, worker))
        conn.commit()
        return True
    finally:
        conn.close()


def complete_step_in_tx(cur, run_id: str, step: str, worker: str, source: str,
                        detail: Optional[dict] = None) -> List[str]:
    """Marca completado + evento + avance, usando la transacción del llamador (p.ej. 2PC)."""
    _lock_run(cur, run_id)
    cur.execute("UPDATE pipeline_steps SET status = 'completed', detail = %s, worker = %s, "
                "finished_at = now() WHERE run_id = %s AND step = %s",
                (Json(detail or {}), worker, run_id, step))
    enqueue(cur, _status_event(run_id, step, "completed", source, worker, detail))
    return advance(cur, run_id, source)


def complete_step(run_id: str, step: str, worker: str, source: str,
                  detail: Optional[dict] = None) -> List[str]:
    conn = connect_catalog()
    try:
        with conn.cursor() as cur:
            queued = complete_step_in_tx(cur, run_id, step, worker, source, detail)
        conn.commit()
        return queued
    finally:
        conn.close()


def fail_step(run_id: str, step: str, worker: str, source: str, error: str) -> None:
    conn = connect_catalog()
    try:
        with conn.cursor() as cur:
            _lock_run(cur, run_id)
            cur.execute("UPDATE pipeline_steps SET status = 'failed', detail = %s, worker = %s, "
                        "finished_at = now() WHERE run_id = %s AND step = %s",
                        (Json({"error": error[:2000]}), worker, run_id, step))
            enqueue(cur, _status_event(run_id, step, "failed", source, worker, {"error": error[:500]}))
            advance(cur, run_id, source)
        conn.commit()
    finally:
        conn.close()


def get_run(run_id: str) -> Optional[dict]:
    conn = connect_catalog(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT run_id, status, sources, sample_mode, with_ml, fail_point, "
                        "requested_by, requested_at, finished_at FROM pipeline_runs WHERE run_id = %s",
                        (run_id,))
            row = cur.fetchone()
            if not row:
                return None
            keys = ("run_id", "status", "sources", "sample_mode", "with_ml", "fail_point",
                    "requested_by", "requested_at", "finished_at")
            run = dict(zip(keys, row))
            cur.execute("SELECT step, status, worker, attempts, detail, queued_at, started_at, "
                        "finished_at FROM pipeline_steps WHERE run_id = %s ORDER BY queued_at, step",
                        (run_id,))
            skeys = ("step", "status", "worker", "attempts", "detail", "queued_at",
                     "started_at", "finished_at")
            run["steps"] = [dict(zip(skeys, r)) for r in cur.fetchall()]
            run["expected_steps"] = expected_steps(run["sources"], run["with_ml"])
            return run
    finally:
        conn.close()


def list_runs(limit: int = 20) -> List[dict]:
    conn = connect_catalog(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT run_id, status, sources, sample_mode, with_ml, requested_at, finished_at "
                        "FROM pipeline_runs ORDER BY requested_at DESC LIMIT %s", (limit,))
            keys = ("run_id", "status", "sources", "sample_mode", "with_ml", "requested_at", "finished_at")
            return [dict(zip(keys, r)) for r in cur.fetchall()]
    finally:
        conn.close()


def execute_step(event: Event, worker: str, source: str, fn: Callable[[], Optional[dict]],
                 complete: bool = True) -> Optional[dict]:
    """Envoltura estándar de un paso: start -> fn -> complete | (fail en el último intento).

    Con complete=False el propio fn registra la finalización (p.ej. dentro de un 2PC).
    """
    step, run_id = event.payload["step"], event.run_id
    if not start_step(run_id, step, worker, source):
        jlog("Paso ya completado; re-entrega ignorada (idempotencia)", source=source,
             run_id=run_id, step=step)
        return None
    try:
        detail = fn()
    except Exception as exc:
        delivery = getattr(event, "delivery", {"attempt": 0, "max": 0})
        if isinstance(exc, PermanentError) or delivery["attempt"] >= delivery["max"]:
            fail_step(run_id, step, worker, source, f"{type(exc).__name__}: {exc}")
        raise
    if complete:
        complete_step(run_id, step, worker, source, detail)
    return detail
