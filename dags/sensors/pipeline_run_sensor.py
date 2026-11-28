"""PipelineRunSensor — espera a que termine una corrida de la nube privada.

Contraste didáctico (orquestación vs. coreografía):
  - Los DAGs minsa_bronze/silver/gold_dag ORQUESTAN: Airflow decide el orden y llama
    a cada tarea (Lambda, Batch) de forma centralizada.
  - En la nube privada el pipeline está COREOGRAFIADO: cada servicio reacciona a
    eventos en RabbitMQ. Airflow solo dispara la corrida y observa su estado por la
    API REST (no conoce ni a los workers ni al broker: bajo acoplamiento).

Modo reschedule: entre consultas el sensor libera su slot del executor.
"""
from __future__ import annotations

import requests
from airflow.exceptions import AirflowException
from airflow.sensors.base import BaseSensorOperator


class PipelineRunSensor(BaseSensorOperator):
    template_fields = ("run_id",)

    def __init__(self, *, run_id: str, api_url: str, fail_on_partial: bool = True, **kwargs):
        super().__init__(**kwargs)
        self.run_id, self.api_url, self.fail_on_partial = run_id, api_url.rstrip("/"), fail_on_partial

    def poke(self, context) -> bool:
        resp = requests.get(f"{self.api_url}/api/v1/pipeline/runs/{self.run_id}", timeout=15)
        resp.raise_for_status()
        run = resp.json()
        estados = {s["step"]: s["status"] for s in run.get("steps", [])}
        self.log.info("Corrida %s: %s | pasos: %s", self.run_id, run["status"], estados)
        if run["status"] == "running":
            return False
        if run["status"] == "partial" and self.fail_on_partial:
            fallidos = [s for s, st in estados.items() if st in ("failed", "skipped")]
            raise AirflowException(f"Corrida parcial; pasos fallidos/omitidos: {fallidos}")
        return True
