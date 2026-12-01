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

Propiedad de los pasos (ver leases.py): reclamar un paso (claim_step) devuelve un dueño y un
`fence`; completar o fallar exige coincidir con ambos, y el reaper recupera los pasos cuyo
worker murió (lease vencido) sin tocar nunca los que siguen latiendo.
"""
from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterable

import psycopg2
from psycopg2 import errors as pg_errors
from psycopg2.extras import Json

from .db import connect_catalog
from .events import Event
from .leases import (
    FANOUT_LEASE_S,
    LEASE_S,
    NIL_OWNER,
    LeaseLost,
    StepContext,
    current_step,
    get_keeper,
    reset_current,
    set_current,
)
from .logs import jlog
from .messaging import Deferred, PermanentError
from .outbox import enqueue, enqueue_command

SOURCES = ("sien_his", "renipress", "digemid", "cie10")
STEP_MAX_ATTEMPTS = int(os.getenv("STEP_MAX_ATTEMPTS", "5"))

# resultados de claim_step
STARTED, BUSY, DONE = "STARTED", "BUSY", "DONE"

# paso -> dependencias
GRAPH: dict[str, list[str]] = {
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


def expected_steps(sources: Iterable[str], with_ml: bool) -> list[str]:
    """Cierre del grafo: pasos alcanzables desde las fuentes pedidas (orden topológico)."""
    expected: list[str] = [f"bronze.{s}" for s in sources if f"bronze.{s}" in GRAPH]
    chosen: set[str] = set(expected)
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

def _lock_run(cur, run_id: str) -> dict | None:
    cur.execute("SELECT run_id, status, sources, sample_mode, with_ml, fail_point "
                "FROM pipeline_runs WHERE run_id = %s FOR UPDATE", (run_id,))
    row = cur.fetchone()
    if not row:
        return None
    return dict(zip(("run_id", "status", "sources", "sample_mode", "with_ml", "fail_point"), row, strict=True))


def _statuses(cur, run_id: str) -> dict[str, str]:
    cur.execute("SELECT step, status FROM pipeline_steps WHERE run_id = %s", (run_id,))
    return dict(cur.fetchall())


def _status_event(run_id: str, step: str, status: str, source: str,
                  worker: str | None = None, detail: dict | None = None) -> Event:
    return Event(type=f"{layer_of(step)}.{status}.{name_of(step)}",
                 payload={"step": step, "status": status, "worker": worker, "detail": detail},
                 source=source, run_id=run_id, correlation_id=run_id)


def _command_event(run: dict, step: str, source: str) -> Event:
    """Comando que ordena ejecutar un paso (lo usan advance() y el reaper al recuperar un paso)."""
    payload = {"step": step, "sample": run["sample_mode"]}
    if layer_of(step) == "gold":
        payload["fail_point"] = run["fail_point"]
    return Event(type=f"{layer_of(step)}.request.{name_of(step)}", payload=payload, source=source,
                 run_id=run["run_id"], correlation_id=run["run_id"])


def create_run(sources: list[str], sample: bool, with_ml: bool, requested_by: str,
               fail_point: str | None = None, source: str = "api-service",
               idempotency_key: str | None = None) -> str:
    """Crea la corrida y encola los comandos Bronze (todo en una transacción local).

    Con `idempotency_key`, una repetición devuelve la MISMA corrida (reintento del cliente, doble clic).
    """
    conn = connect_catalog()
    try:
        if idempotency_key:
            with conn.cursor() as cur:
                cur.execute("SELECT run_id::text FROM pipeline_runs WHERE idempotency_key = %s", (idempotency_key,))
                row = cur.fetchone()
            conn.rollback()
            if row:
                return row[0]
        run_id = str(uuid.uuid4())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO pipeline_runs (run_id, sources, sample_mode, with_ml, fail_point, requested_by, "
                    "idempotency_key) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (run_id, list(sources), sample, with_ml, fail_point, requested_by, idempotency_key))
                enqueue(cur, Event(type="pipeline.run.requested",
                                   payload={"status": "requested", "sources": list(sources)},
                                   source=source, run_id=run_id, correlation_id=run_id))
                advance(cur, run_id, source)
            conn.commit()
        except pg_errors.UniqueViolation:
            # Dos peticiones simultáneas con la misma clave: la otra ganó; se devuelve su corrida.
            conn.rollback()
            with conn.cursor() as cur:
                cur.execute("SELECT run_id::text FROM pipeline_runs WHERE idempotency_key = %s", (idempotency_key,))
                return cur.fetchone()[0]
        return run_id
    finally:
        conn.close()


def advance(cur, run_id: str, source: str) -> list[str]:
    """Encola los pasos listos, propaga 'skipped' y cierra la corrida si terminó.

    Debe llamarse dentro de una transacción que ya tenga (o tomará aquí) el lock de la corrida.
    """
    run = _lock_run(cur, run_id)
    if run is None:
        return []
    expected = expected_steps(run["sources"], run["with_ml"])
    statuses = _statuses(cur, run_id)
    queued: list[str] = []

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
                enqueue_command(cur, _command_event(run, step, source))

    if run["status"] == "running" and all(statuses.get(s) in TERMINAL for s in expected):
        final = "completed" if all(statuses[s] == "completed" for s in expected) else "partial"
        cur.execute("UPDATE pipeline_runs SET status = %s, finished_at = now() "
                    "WHERE run_id = %s AND status = 'running'", (final, run_id))
        enqueue(cur, Event(type=f"pipeline.run.{final}",
                           payload={"status": final, "steps": statuses},
                           source=source, run_id=run_id, correlation_id=run_id))
        jlog("Corrida finalizada", source=source, run_id=run_id, status=final)
    return queued


# ── Propiedad de los pasos: reclamar, completar, fallar, traspasar ───────────

def _ownership_clause(ctx: StepContext | None) -> tuple[str, tuple]:
    """Condición de propiedad para UPDATE sobre pipeline_steps.

    Con contexto: el paso debe seguir siendo de ESTE worker (mismo owner_token y mismo fence).
    Sin contexto: solo un paso COLECTIVO traspasado (fan-out, sin dueño) o aún en cola puede tocarse; un paso con
    dueño vivo jamás se completa ni se falla "a ciegas".
    """
    if ctx is not None:
        return " AND owner_token = %s AND fence = %s", (ctx.owner_token, ctx.fence)
    return " AND owner_token IS NULL", ()


def claim_step(run_id: str, step: str, worker: str, source: str) -> tuple[str, StepContext | None]:
    """Reclama un paso de forma atómica. Devuelve (STARTED, ctx) | (BUSY, None) | (DONE, None).

      DONE     el paso ya terminó (re-entrega): no se vuelve a ejecutar.
      BUSY     otro worker lo tiene con un lease VIGENTE: se aplaza sin consumir reintentos.
      STARTED  es de este worker: `fence` + 1 y un owner_token nuevo. Si el lease anterior estaba vencido
               (el dueño murió) es un takeover: el dueño anterior queda cercado y no podrá escribir.
    """
    conn = connect_catalog()
    try:
        with conn.cursor() as cur:
            # Si una transacción 2PC in-doubt retiene la fila, no se espera sin límite: el consumidor reintenta.
            cur.execute("SET LOCAL lock_timeout = '30s'")
            _lock_run(cur, run_id)
            cur.execute("SELECT status, fence FROM pipeline_steps WHERE run_id = %s AND step = %s FOR UPDATE",
                        (run_id, step))
            row = cur.fetchone()
            fence_prev = int(row[1]) if row else 0
            if row and row[0] in ("completed", "skipped"):
                conn.rollback()
                return DONE, None
            if row and row[0] == "running":
                cur.execute("SELECT lease_expires_at > now() FROM step_leases WHERE run_id = %s AND step = %s",
                            (run_id, step))
                lease = cur.fetchone()
                if lease and lease[0]:
                    conn.rollback()
                    return BUSY, None
            token = str(uuid.uuid4())
            fence = fence_prev + 1
            cur.execute(
                "INSERT INTO pipeline_steps (run_id, step, status, worker, attempts, started_at, owner_token, fence) "
                "VALUES (%s, %s, 'running', %s, 1, now(), %s, %s) "
                "ON CONFLICT (run_id, step) DO UPDATE SET status = 'running', worker = EXCLUDED.worker, "
                "attempts = pipeline_steps.attempts + 1, started_at = now(), "
                "owner_token = EXCLUDED.owner_token, fence = EXCLUDED.fence",
                (run_id, step, worker, token, fence))
            cur.execute(
                "INSERT INTO step_leases (run_id, step, owner_token, fence, heartbeat_at, lease_expires_at) "
                "VALUES (%s, %s, %s, %s, now(), now() + make_interval(secs => %s)) "
                "ON CONFLICT (run_id, step) DO UPDATE SET owner_token = EXCLUDED.owner_token, "
                "fence = EXCLUDED.fence, heartbeat_at = now(), lease_expires_at = EXCLUDED.lease_expires_at",
                (run_id, step, token, fence, LEASE_S))
            enqueue(cur, _status_event(run_id, step, "started", source, worker))
        conn.commit()
    finally:
        conn.close()
    ctx = StepContext(run_id=run_id, step=step, worker=worker, owner_token=token, fence=fence)
    get_keeper().register(ctx)
    return STARTED, ctx


def complete_step_in_tx(cur, run_id: str, step: str, worker: str, source: str,
                        detail: dict | None = None, ctx: StepContext | None = None) -> list[str]:
    """Marca completado + evento + avance, usando la transacción del llamador (p.ej. la 2PC).

    CERCADO: el UPDATE exige que el paso siga siendo de este worker. Si no lo es lanza LeaseLost y, como el
    outbox se escribe en la MISMA transacción, el evento de un worker obsoleto se revierte con ella.
    """
    ctx = ctx or current_step()
    _lock_run(cur, run_id)
    clausula, params = _ownership_clause(ctx)
    cur.execute("UPDATE pipeline_steps SET status = 'completed', detail = %s, worker = %s, "
                "finished_at = now(), owner_token = NULL "
                "WHERE run_id = %s AND step = %s AND status = 'running'" + clausula,
                (Json(detail or {}), worker, run_id, step, *params))
    if cur.rowcount != 1:
        raise LeaseLost(f"{step}: ya no es de este worker (otro lo completó, lo tomó o lo recuperó el reaper)")
    cur.execute("DELETE FROM step_leases WHERE run_id = %s AND step = %s", (run_id, step))
    enqueue(cur, _status_event(run_id, step, "completed", source, worker, detail))
    return advance(cur, run_id, source)


def complete_step(run_id: str, step: str, worker: str, source: str,
                  detail: dict | None = None, ctx: StepContext | None = None) -> list[str]:
    ctx = ctx or current_step()
    conn = connect_catalog()
    try:
        with conn.cursor() as cur:
            queued = complete_step_in_tx(cur, run_id, step, worker, source, detail, ctx)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    if ctx is not None:
        get_keeper().unregister(ctx)
    return queued


def fail_step(run_id: str, step: str, worker: str, source: str, error: str,
              ctx: StepContext | None = None) -> bool:
    """Marca el paso como fallido. Devuelve False (sin efectos) si el paso ya no es de este worker o ya terminó.

    Solo transita desde queued|running: antes no había guarda y un fallo tardío degradaba un paso `completed`.
    """
    ctx = ctx or current_step()
    conn = connect_catalog()
    try:
        with conn.cursor() as cur:
            _lock_run(cur, run_id)
            clausula, params = _ownership_clause(ctx)
            cur.execute("UPDATE pipeline_steps SET status = 'failed', detail = %s, worker = %s, "
                        "finished_at = now(), owner_token = NULL "
                        "WHERE run_id = %s AND step = %s AND status IN ('queued', 'running')" + clausula,
                        (Json({"error": error[:2000]}), worker, run_id, step, *params))
            if cur.rowcount != 1:
                conn.rollback()
                return False
            cur.execute("DELETE FROM step_leases WHERE run_id = %s AND step = %s", (run_id, step))
            enqueue(cur, _status_event(run_id, step, "failed", source, worker, {"error": error[:500]}))
            advance(cur, run_id, source)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    if ctx is not None:
        get_keeper().unregister(ctx)
    return True


def handoff_step(ctx: StepContext) -> None:
    """Traspasa un paso a su fase COLECTIVA (scatter-gather).

    El worker que hizo el scatter termina, pero el paso sigue `running` hasta que el reduce de OTRO worker lo
    complete. Se quita el dueño (owner_token NULL) y el lease pasa a NIL_OWNER con una caducidad larga que cada
    partición procesada renueva (touch_collective_lease): si no hay progreso, el reaper recupera el paso.
    """
    conn = connect_catalog()
    try:
        with conn.cursor() as cur:
            _lock_run(cur, ctx.run_id)
            cur.execute("UPDATE pipeline_steps SET owner_token = NULL WHERE run_id = %s AND step = %s "
                        "AND status = 'running' AND owner_token = %s AND fence = %s",
                        (ctx.run_id, ctx.step, ctx.owner_token, ctx.fence))
            if cur.rowcount != 1:
                raise LeaseLost(f"{ctx.step}: no se pudo traspasar, ya no es de este worker")
            cur.execute("UPDATE step_leases SET owner_token = %s, heartbeat_at = now(), "
                        "lease_expires_at = now() + make_interval(secs => %s) WHERE run_id = %s AND step = %s",
                        (NIL_OWNER, FANOUT_LEASE_S, ctx.run_id, ctx.step))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    get_keeper().unregister(ctx)


def touch_collective_lease(run_id: str, step: str) -> bool:
    """Una partición procesada = progreso: renueva el lease del paso colectivo (evita que el reaper lo recupere)."""
    conn = connect_catalog(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE step_leases SET heartbeat_at = now(), lease_expires_at = now() + make_interval(secs => %s) "
                        "WHERE run_id = %s AND step = %s AND owner_token = %s",
                        (FANOUT_LEASE_S, run_id, step, NIL_OWNER))
            return cur.rowcount == 1
    finally:
        conn.close()


def reap_abandoned_steps(source: str, limit: int = 20) -> int:
    """Recupera los pasos `running` cuyo lease VENCIÓ (el worker murió o quedó incomunicado).

    Nunca toca un paso que sigue latiendo, por largo que sea. Orden de bloqueo = el del claim (corrida y luego
    paso), así que no hay interbloqueo; si la fila del paso está retenida por una transacción in-doubt (2PC),
    `lock_timeout` hace que se omita y se reintente en el siguiente ciclo.
    Acción: reencola el comando (el claim posterior hará takeover y cercará al dueño anterior) o, si ya agotó
    STEP_MAX_ATTEMPTS, lo marca `failed`.
    """
    recuperados = 0
    conn = connect_catalog()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT s.run_id::text, s.step FROM pipeline_steps s "
                        "JOIN step_leases l ON l.run_id = s.run_id AND l.step = s.step "
                        "WHERE s.status = 'running' AND l.lease_expires_at < now() "
                        "ORDER BY l.lease_expires_at LIMIT %s", (limit,))
            candidatos = cur.fetchall()
        conn.rollback()
        for run_id, step in candidatos:
            try:
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL lock_timeout = '1500ms'")
                    run = _lock_run(cur, run_id)
                    if run is None:
                        conn.rollback()
                        continue
                    cur.execute("SELECT s.attempts, s.status, l.lease_expires_at < now() FROM pipeline_steps s "
                                "JOIN step_leases l ON l.run_id = s.run_id AND l.step = s.step "
                                "WHERE s.run_id = %s AND s.step = %s FOR UPDATE OF s", (run_id, step))
                    fila = cur.fetchone()
                    if not fila or fila[1] != "running" or not fila[2]:
                        conn.rollback()             # el dueño reanudó el latido o el paso terminó: no se toca
                        continue
                    if fila[0] >= STEP_MAX_ATTEMPTS:
                        cur.execute("UPDATE pipeline_steps SET status = 'failed', detail = %s, finished_at = now(), "
                                    "owner_token = NULL WHERE run_id = %s AND step = %s",
                                    (Json({"error": f"lease expirado tras {fila[0]} intentos"}), run_id, step))
                        cur.execute("DELETE FROM step_leases WHERE run_id = %s AND step = %s", (run_id, step))
                        enqueue(cur, _status_event(run_id, step, "failed", source, None,
                                                   {"error": f"lease expirado tras {fila[0]} intentos"}))
                        advance(cur, run_id, source)
                    else:
                        cur.execute("UPDATE pipeline_steps SET status = 'queued', worker = NULL, owner_token = NULL "
                                    "WHERE run_id = %s AND step = %s", (run_id, step))
                        cur.execute("DELETE FROM step_leases WHERE run_id = %s AND step = %s", (run_id, step))
                        enqueue_command(cur, _command_event(run, step, source))
                conn.commit()
                recuperados += 1
                jlog("Paso abandonado recuperado por el reaper", source=source, run_id=run_id, step=step,
                     intentos=fila[0])
            except (pg_errors.LockNotAvailable, psycopg2.OperationalError):
                conn.rollback()                      # retenido por una transacción in-doubt: se reintenta luego
    finally:
        conn.close()
    return recuperados


def get_run(run_id: str) -> dict | None:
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
            run = dict(zip(keys, row, strict=True))
            cur.execute("SELECT s.step, s.status, s.worker, s.attempts, s.detail, s.queued_at, s.started_at, "
                        "s.finished_at, s.fence, l.heartbeat_at, l.lease_expires_at "
                        "FROM pipeline_steps s LEFT JOIN step_leases l ON l.run_id = s.run_id AND l.step = s.step "
                        "WHERE s.run_id = %s ORDER BY s.queued_at, s.step", (run_id,))
            skeys = ("step", "status", "worker", "attempts", "detail", "queued_at",
                     "started_at", "finished_at", "fence", "heartbeat_at", "lease_expires_at")
            run["steps"] = [dict(zip(skeys, r, strict=True)) for r in cur.fetchall()]
            run["expected_steps"] = expected_steps(run["sources"], run["with_ml"])
            return run
    finally:
        conn.close()


def list_runs(limit: int = 20) -> list[dict]:
    conn = connect_catalog(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT run_id, status, sources, sample_mode, with_ml, requested_at, finished_at "
                        "FROM pipeline_runs ORDER BY requested_at DESC LIMIT %s", (limit,))
            keys = ("run_id", "status", "sources", "sample_mode", "with_ml", "requested_at", "finished_at")
            return [dict(zip(keys, r, strict=True)) for r in cur.fetchall()]
    finally:
        conn.close()


def execute_step(event: Event, worker: str, source: str, fn: Callable[[], dict | None],
                 complete: bool = True, handoff: bool = False) -> dict | None:
    """Envoltura estándar de un paso: claim -> fn -> complete | (fail en el último intento).

    Con complete=False el propio fn registra la finalización (p.ej. dentro de una 2PC); con handoff=True el paso
    pasa a su fase colectiva y lo completará otro worker (scatter-gather).

    Si el worker pierde el paso a mitad de camino (LeaseLost) descarta su resultado sin producir ningún efecto:
    el destino del paso es del dueño actual o del reaper.
    """
    step, run_id = event.payload["step"], event.run_id
    if run_id is None:
        raise PermanentError("el comando de un paso debe traer run_id")
    estado, ctx = claim_step(run_id, step, worker, source)
    if estado == DONE:
        jlog("Paso ya completado; re-entrega ignorada (idempotencia)", source=source, run_id=run_id, step=step)
        return None
    if estado == BUSY or ctx is None:
        raise Deferred(f"{step} lo tiene otro worker con un lease vigente")
    token = set_current(ctx)
    try:
        try:
            detail = fn()
        except LeaseLost as exc:
            jlog("El worker perdió el paso; se descarta su resultado", source=source, level="WARNING",
                 run_id=run_id, step=step, motivo=str(exc))
            return None
        except Exception as exc:
            delivery = getattr(event, "delivery", {"attempt": 0, "max": 0})
            if isinstance(exc, PermanentError) or delivery["attempt"] >= delivery["max"]:
                fail_step(run_id, step, worker, source, f"{type(exc).__name__}: {exc}", ctx=ctx)
            raise
        try:
            if handoff:
                handoff_step(ctx)
            elif complete:
                complete_step(run_id, step, worker, source, detail, ctx=ctx)
        except LeaseLost as exc:
            jlog("El worker perdió el paso al completarlo; se descarta su resultado", source=source,
                 level="WARNING", run_id=run_id, step=step, motivo=str(exc))
            return None
        return detail
    finally:
        reset_current(token)
        get_keeper().unregister(ctx)
