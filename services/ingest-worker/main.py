"""ingest-worker — capa Bronze de la nube privada.

Equivalente en contenedor de las 4 Lambdas de src/01_bronze/lambdas/: misma lógica de
negocio (sources/*.run), misma plomería (state por fuente + auditoría en S3/SeaweedFS),
pero activada por comandos AMQP en vez de invocaciones de Lambda:

    minsa.commands  bronze.request.<fuente>  ->  cola q.bronze  (competing consumers)

Al terminar, el estado del paso y el evento bronze.completed.<fuente> se escriben en
el catálogo + outbox en una sola transacción (ver minsa_dist.pipeline).
"""
from __future__ import annotations

import importlib
import os
from datetime import datetime

from minsa_dist.logs import jlog
from minsa_dist.messaging import EXCHANGE_COMMANDS, Consumer, PermanentError, QueueSpec
from minsa_dist.pipeline import execute_step, name_of
from minsa_dist.service import Service, add_src_paths, amqp_url

add_src_paths()

SOURCE_MODULES = {
    "sien_his": "sources.sien_his_source",
    "renipress": "sources.renipress_source",
    "digemid": "sources.digemid_source",
    "cie10": "sources.cie10_source",
}

svc = Service("ingest-worker", tags=["layer:bronze", "worker", "protocol:amqp"],
              port=int(os.getenv("HEALTH_PORT", "8080")))


def ingest(source: str) -> dict:
    """Plomería idéntica a lambdas/<fuente>/handler.py (state -> run -> state -> auditoría)."""
    from audit.audit_logger import save_run_report
    from storage.s3_client import read_state, write_state

    module = importlib.import_module(SOURCE_MODULES[source])
    execution_id = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    start = datetime.utcnow()
    source_state = read_state(source)
    try:
        result, patch = module.run({source: source_state})
        status = result.get("status", "unknown")
        if patch:
            write_state(source, {**source_state, **patch})
    except Exception as exc:  # noqa: BLE001
        result, status = {"source": source, "status": "error", "error": str(exc)}, "error"
    end = datetime.utcnow()
    audit_key = save_run_report(execution_id=execution_id, pipeline_name=f"bronze_{source}",
                                start_time=start, end_time=end, status=status, results=[result])
    if status == "error":
        raise RuntimeError(f"Ingesta {source} falló: {result.get('error')}")
    return {"status": status, "audit_key": audit_key,
            "duration_s": round((end - start).total_seconds(), 2),
            "files": result.get("files_uploaded") or result.get("total_files") or result.get("uploaded")}


def handle(event):
    source = name_of(event.payload["step"])
    if source not in SOURCE_MODULES:
        raise PermanentError(f"Fuente desconocida: {source}")
    jlog("Ingesta solicitada", source=svc.name, fuente=source, run_id=event.run_id,
         sample=event.payload.get("sample"))
    return execute_step(event, svc.worker, svc.name, lambda: ingest(source))


if __name__ == "__main__":
    svc.start()
    consumer = Consumer(amqp_url(), svc.name, prefetch=1)
    consumer.add(QueueSpec("q.bronze", [(EXCHANGE_COMMANDS, "bronze.request.*")],
                           retry_delay_ms=10000, max_retries=2), handle)
    svc.on_stop(consumer.stop)
    consumer.run()
