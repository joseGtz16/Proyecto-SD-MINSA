"""silver-worker — capa Silver de la nube privada (escalable: --scale silver-worker=N).

Colas (competing consumers: cada mensaje lo procesa UNA réplica):
    q.silver             silver.request.<dataset>           jobs completos (scripts de src/02_silver)
    q.silver.partitions  silver.partition.digemid_detalle   tareas "map" del scatter-gather

Scatter-gather de DIGEMID detalle (antes: multiprocessing.Pool en UNA máquina):
    1. scatter: la réplica que recibe silver.request.digemid_detalle lista los Excel de
       Bronze y encola una partición por archivo (outbox -> RabbitMQ).
    2. map:     cualquier réplica toma una partición, ejecuta process_key() (la MISMA
       función del script original) y deja su resultado en silver/digemid/_parts/<run>/.
    3. gather:  cada map hace SADD de su índice en Redis (idempotente ante re-entregas);
       la réplica que ve SCARD == total y gana SET NX ejecuta el reduce (finalize()).
"""
from __future__ import annotations

import importlib
import os
import runpy
import time

from minsa_dist import storage
from minsa_dist.db import connect_catalog
from minsa_dist.events import Event
from minsa_dist.locks import redis_client
from minsa_dist.logs import jlog
from minsa_dist.messaging import EXCHANGE_COMMANDS, Consumer, PermanentError, QueueSpec
from minsa_dist.outbox import enqueue, enqueue_command
from minsa_dist.pipeline import complete_step, execute_step, fail_step, name_of
from minsa_dist.service import Service, add_src_paths, amqp_url

add_src_paths()
REPO = os.getenv("REPO_ROOT", "/app")

JOBS = {
    "his": "silver_his.py",
    "dci": "silver_dci.py",
    "reni": "silver_reni.py",
    "digemid": "silver_digemid.py",
}
STEP_DETALLE = "silver.digemid_detalle"
PARTS_PREFIX = "silver/digemid/_parts"

svc = Service("silver-worker", tags=["layer:silver", "worker", "protocol:amqp", "scatter-gather"],
              port=int(os.getenv("HEALTH_PORT", "8080")))
svc.stats.update({"jobs": 0, "particiones": 0, "reduces": 0})


def run_script(script: str) -> dict:
    """Ejecuta un script Silver original sin modificarlo (como lo hacía AWS Batch)."""
    t0 = time.time()
    try:
        runpy.run_path(os.path.join(REPO, "src", "02_silver", script), run_name="__main__")
    except SystemExit as exc:          # los scripts usan sys.exit(1) ante datos inválidos
        if exc.code not in (None, 0):
            raise PermanentError(f"{script} terminó con código {exc.code} "
                                 "(sin datos de entrada o quality gate no superado)") from None
    svc.stats["jobs"] += 1
    return {"script": script, "duration_s": round(time.time() - t0, 1)}


def _detalle():
    return importlib.import_module("silver_digemid_detalle")


def _acotar_periodos(sdd, files: list) -> list:
    """Modo muestra: solo los N periodos más recientes (DIGEMID_DETALLE_MAX_PERIODOS).

    Cada corrida en SAMPLE_MODE trae meses nuevos a Bronze; con "all" el scatter crecería
    en cada corrida (8 -> 16 -> 20 particiones de ~2-3 min). El modelo t+1 necesita >= 3
    periodos, por eso el tope por defecto es 4. Con SAMPLE_MODE=false no se acota.
    """
    n = int(os.getenv("DIGEMID_DETALLE_MAX_PERIODOS", "4"))
    if os.getenv("SAMPLE_MODE", "false").lower() not in ("1", "true", "yes") or n <= 0:
        return files
    recientes = set(sorted({sdd.parse_key(k)[1] for k in files}, reverse=True)[:n])
    return [k for k in files if sdd.parse_key(k)[1] in recientes]


def scatter(event: Event) -> dict:
    sdd = _detalle()
    # Igual que ENV_EXTRA de dags/minsa_silver_dag.py: "all" SOLO para el detalle (panel
    # temporal para el modelo t+1). silver_digemid.py (RESUMEN) usa el último mes por región.
    previo = os.environ.get("DIGEMID_PERIODOS")
    os.environ["DIGEMID_PERIODOS"] = os.getenv("DIGEMID_DETALLE_PERIODOS", "all")
    try:
        files = _acotar_periodos(sdd, sdd.select_files())
    except SystemExit:
        raise PermanentError("No hay archivos DIGEMID en Bronze") from None
    finally:
        if previo is None:
            os.environ.pop("DIGEMID_PERIODOS", None)
        else:
            os.environ["DIGEMID_PERIODOS"] = previo
    job_id = event.run_id
    r = redis_client()
    r.delete(f"sg:{job_id}:done", f"sg:{job_id}:reduced")
    r.set(f"sg:{job_id}:total", len(files), ex=86400)
    storage.delete_prefix(f"{PARTS_PREFIX}/{job_id}/")
    conn = connect_catalog()
    try:
        with conn.cursor() as cur:
            for i, key in enumerate(files):
                enqueue_command(cur, event.child(
                    "silver.partition.digemid_detalle",
                    {"step": STEP_DETALLE, "job_id": job_id, "key": key, "index": i, "total": len(files)},
                    svc.worker))
        conn.commit()
    finally:
        conn.close()
    jlog("Scatter: particiones encoladas", source=svc.name, run_id=job_id, total=len(files))
    return {"partitions": len(files)}


def handle_request(event: Event):
    dataset = name_of(event.payload["step"])
    if dataset == "digemid_detalle":
        # El paso queda 'running' hasta que el reduce lo complete.
        return execute_step(event, svc.worker, svc.name, lambda: scatter(event), complete=False)
    if dataset not in JOBS:
        raise PermanentError(f"Dataset Silver desconocido: {dataset}")
    return execute_step(event, svc.worker, svc.name, lambda: run_script(JOBS[dataset]))


def handle_partition(event: Event):
    import pandas as pd

    p = event.payload
    job_id, index, total = p["job_id"], int(p["index"]), int(p["total"])
    r = redis_client()
    done_key = f"sg:{job_id}:done"
    if not r.sismember(done_key, index):
        sdd = _detalle()
        _, records = sdd.process_key(p["key"])
        storage.write_parquet(f"{PARTS_PREFIX}/{job_id}/{index:05d}.parquet", pd.DataFrame(records))
        r.sadd(done_key, index)
        r.expire(done_key, 86400)
        svc.stats["particiones"] += 1
        jlog("Map: partición procesada", source=svc.name, run_id=job_id, index=index,
             total=total, filas=len(records), archivo=os.path.basename(p["key"]))
    done = r.scard(done_key)
    _progress(event, done, total)
    if done >= total and r.set(f"sg:{job_id}:reduced", svc.worker, nx=True, ex=86400):
        try:
            reduce(event, job_id, total)
        except Exception as exc:
            r.delete(f"sg:{job_id}:reduced")          # permite reintentar el reduce
            delivery = getattr(event, "delivery", {"attempt": 0, "max": 0})
            if isinstance(exc, PermanentError) or delivery["attempt"] >= delivery["max"]:
                fail_step(event.run_id, STEP_DETALLE, svc.worker, svc.name, str(exc))
            raise


def _progress(event: Event, done: int, total: int) -> None:
    conn = connect_catalog()
    try:
        with conn.cursor() as cur:
            enqueue(cur, event.child("silver.progress.digemid_detalle",
                                     {"step": STEP_DETALLE, "done": done, "total": total,
                                      "worker": svc.worker}, svc.worker))
        conn.commit()
    finally:
        conn.close()


def reduce(event: Event, job_id: str, total: int) -> None:
    import pandas as pd

    t0 = time.time()
    keys = storage.list_keys(f"{PARTS_PREFIX}/{job_id}/", ".parquet")
    frames = [storage.read_parquet(k) for k in keys]
    frames = [f for f in frames if not f.empty]
    records = pd.concat(frames, ignore_index=True).to_dict("records") if frames else []
    jlog("Reduce: uniendo particiones", source=svc.name, run_id=job_id, partes=len(keys),
         filas=len(records))
    try:
        _detalle().finalize(records, t0)
    except SystemExit:
        raise PermanentError("Reduce: sin registros o quality gate no superado") from None
    storage.delete_prefix(f"{PARTS_PREFIX}/{job_id}/")
    svc.stats["reduces"] += 1
    complete_step(event.run_id, STEP_DETALLE, svc.worker, svc.name,
                  {"partitions": total, "rows": len(records), "reduce_s": round(time.time() - t0, 1)})


if __name__ == "__main__":
    svc.start()
    consumer = Consumer(amqp_url(), svc.name, prefetch=1)
    consumer.add(QueueSpec("q.silver", [(EXCHANGE_COMMANDS, "silver.request.*")],
                           retry_delay_ms=5000, max_retries=2), handle_request)
    consumer.add(QueueSpec("q.silver.partitions", [(EXCHANGE_COMMANDS, "silver.partition.*")],
                           retry_delay_ms=3000, max_retries=3), handle_partition)
    svc.on_stop(consumer.stop)
    consumer.run()
