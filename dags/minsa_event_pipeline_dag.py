"""minsa_event_pipeline_dag — dispara el pipeline coreografiado de la nube privada.

    iniciar_corrida (POST /api/v1/pipeline/runs)  ->  esperar_corrida (PipelineRunSensor)

Requiere MINSA_API_URL (por defecto http://api-service:8000, red del compose de la
nube privada; ver perfil 'airflow' en compose.private-cloud.yaml).
"""
from __future__ import annotations

import os
import sys
from datetime import datetime

import requests
from airflow import DAG
from airflow.operators.python import PythonOperator

sys.path.insert(0, os.path.dirname(__file__))
from sensors.pipeline_run_sensor import PipelineRunSensor  # noqa: E402

API_URL = os.getenv("MINSA_API_URL", "http://api-service:8000")


def _auth_headers() -> dict:
    """OAuth2 client credentials (máquina a máquina) si OIDC_TOKEN_URL está definido.

    Airflow no es una persona: usa una cuenta de servicio (cliente confidencial con rol
    'operador'), no el usuario/contraseña de alguien. Con AUTH_ENABLED=false no envía token.
    """
    token_url = os.getenv("OIDC_TOKEN_URL")
    if os.getenv("AUTH_ENABLED", "false").lower() not in ("1", "true", "yes") or not token_url:
        return {}
    resp = requests.post(token_url, timeout=15, data={
        "grant_type": "client_credentials",
        "client_id": os.environ["OIDC_CLIENT_ID"],
        "client_secret": os.environ["OIDC_CLIENT_SECRET"],
    })
    resp.raise_for_status()
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _iniciar(**context):
    params = context["params"]
    resp = requests.post(f"{API_URL}/api/v1/pipeline/runs", timeout=30, headers=_auth_headers(), json={
        "sources": params["sources"], "with_ml": params["with_ml"],
        "fail_point": params.get("fail_point") or None,
    })
    resp.raise_for_status()
    run = resp.json()
    print(f"Corrida creada: {run['run_id']} | pasos esperados: {run['expected_steps']}")
    return run["run_id"]


with DAG(
    dag_id="minsa_event_pipeline_dag",
    description="Orquestación mínima sobre el pipeline coreografiado por eventos (RabbitMQ)",
    start_date=datetime(2026, 1, 1),
    schedule=None,
    catchup=False,
    tags=["sistemas-distribuidos", "nube-privada", "eventos"],
    params={"sources": ["sien_his", "renipress", "digemid", "cie10"], "with_ml": False,
            "fail_point": ""},
) as dag:
    iniciar = PythonOperator(task_id="iniciar_corrida", python_callable=_iniciar)
    esperar = PipelineRunSensor(
        task_id="esperar_corrida",
        run_id="{{ ti.xcom_pull(task_ids='iniciar_corrida') }}",
        api_url=API_URL,
        mode="reschedule",
        poke_interval=30,
        timeout=4 * 3600,
    )
    iniciar >> esperar
