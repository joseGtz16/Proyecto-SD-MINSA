"""ml-worker — entrenamiento/inferencia ML y servidor RPC de simulación.

Colas:
    q.ml            ml.request.<anemia|digemid>   pipelines ML (scripts de src/ml sin cambios)
    q.rpc.simulate  ml.rpc.simulate               RPC request/reply (reply_to + correlation_id)

La simulación de escenarios era una ruta de la Lambda monolítica mobile_api. Aquí es
un microservicio independiente que el api-service invoca por RPC sobre AMQP: el
cliente no conoce la ubicación del servidor (transparencia de ubicación) y varias
réplicas reparten las llamadas (transparencia de replicación).
"""
from __future__ import annotations

import os
import runpy
import time

from minsa_dist.events import Event
from minsa_dist.logs import jlog
from minsa_dist.messaging import EXCHANGE_COMMANDS, Consumer, PermanentError, QueueSpec
from minsa_dist.pipeline import execute_step, name_of
from minsa_dist.service import Service, add_src_paths, amqp_url, load_mobile_api

add_src_paths()
REPO = os.getenv("REPO_ROOT", "/app")

# Orden de ml_config.MODELS / minsa_ml_*_dag.py: anemia_risk ANTES de infer_anemia.
PIPELINES = {
    "anemia": ["train_anemia_risk_model", "train_anemia_model", "infer_anemia"],
    "digemid": ["train_digemid_model", "train_anomaly_model", "infer_digemid", "infer_anomaly"],
}

svc = Service("ml-worker", tags=["layer:ml", "worker", "protocol:amqp", "rpc:simulate"],
              port=int(os.getenv("HEALTH_PORT", "8080")))
svc.stats.update({"pipelines": 0, "rpc_simulaciones": 0})


def run_ml(pipeline: str) -> dict:
    timings = {}
    for script in PIPELINES[pipeline]:
        t0 = time.time()
        jlog("Ejecutando script ML", source=svc.name, script=script)
        try:
            runpy.run_path(os.path.join(REPO, "src", "ml", f"{script}.py"), run_name="__main__")
        except SystemExit as exc:
            if exc.code not in (None, 0):
                raise PermanentError(f"{script} terminó con código {exc.code}") from None
        timings[script] = round(time.time() - t0, 1)
    svc.stats["pipelines"] += 1
    return {"scripts": timings}


def handle_ml(event: Event):
    pipeline = name_of(event.payload["step"])
    if pipeline not in PIPELINES:
        raise PermanentError(f"Pipeline ML desconocido: {pipeline}")
    return execute_step(event, svc.worker, svc.name, lambda: run_ml(pipeline))


def handle_simulate(event: Event) -> dict:
    p = event.payload
    departamento = str(p.get("departamento", "")).strip()
    if not departamento:
        return {"error": "parámetro 'departamento' requerido"}
    try:
        result = load_mobile_api().simular(departamento, float(p.get("reduccion_stock", 0)),
                                           float(p.get("incremento_anemia", 0)))
    except Exception as exc:  # noqa: BLE001 — en RPC el error viaja en la respuesta
        jlog("Simulación fallida", source=svc.name, level="ERROR", error=str(exc))
        return {"error": str(exc)}
    svc.stats["rpc_simulaciones"] += 1
    result["atendido_por"] = svc.worker
    return result


if __name__ == "__main__":
    svc.start()
    consumer = Consumer(amqp_url(), svc.name, prefetch=1)
    consumer.add(QueueSpec("q.ml", [(EXCHANGE_COMMANDS, "ml.request.*")],
                           retry_delay_ms=15000, max_retries=1), handle_ml)
    consumer.add(QueueSpec("q.rpc.simulate", [(EXCHANGE_COMMANDS, "ml.rpc.simulate")],
                           retry_delay_ms=1000, max_retries=0), handle_simulate)
    svc.on_stop(consumer.stop)
    consumer.run()
