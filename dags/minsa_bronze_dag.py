"""
minsa_bronze_dag.py — Capa Bronze (ingesta) en AWS Lambda.
Invoca las 4 Lambdas de ingesta EN PARALELO (cada una con su state aislado en
bronze/_state/{source}.json) y notifica por SES. Schedule independiente: 02:00 UTC.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from airflow import DAG
from airflow.providers.amazon.aws.operators.lambda_function import LambdaInvokeFunctionOperator
from airflow.operators.empty import EmptyOperator
from airflow.utils.trigger_rule import TriggerRule

from alerts.email_alerts import enviar_alerta_exito_ses_html, enviar_alerta_ses_html

default_args = {
    "owner": "data-engineering",
    "retries": 1,
    "retry_delay": timedelta(minutes=5),
    "depend_on_past": False,
    "on_failure_callback": enviar_alerta_ses_html,
}

with DAG(
    dag_id="minsa_bronze_dag",
    description="Bronze MINSA — 4 Lambdas de ingesta en paralelo",
    schedule=None,
    start_date=datetime(2026, 1, 1),
    catchup=False,
    default_args=default_args,
    max_active_runs=1,
    tags=["minsa", "bronze", "ingesta", "lambda"],
) as dag:

    start = EmptyOperator(task_id="start")

    # Una tarea por fuente; corren en paralelo (states aislados -> sin colisiones)
    lambdas = {}
    for source in ["cie10", "renipress", "sien_his", "digemid"]:
        lambdas[source] = LambdaInvokeFunctionOperator(
            task_id=f"ingest_{source}",
            retries=0 if source == "digemid" else 1,
            function_name=f"minsa-bronze-{source}",
            # Esperar los 900 s de Lambda y evitar reinvocar una descarga en curso.
            botocore_config={"read_timeout": 930, "retries": {"total_max_attempts": 1}},
            # invocación síncrona; si la Lambda lanza error, la tarea falla
        )

    bronze_done = EmptyOperator(
        task_id="bronze_done",
        trigger_rule=TriggerRule.ALL_SUCCESS,
        on_success_callback=enviar_alerta_exito_ses_html,
    )

    start >> list(lambdas.values()) >> bronze_done
