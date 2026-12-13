"""Reprocesa Silver por fuente sin volver a consultar los portales externos."""
from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.python import PythonOperator

from continuidad import KEYS, publish

with DAG(
    dag_id="minsa_continuidad_dag",
    description="Silver a Redshift y S3 por fuente. Uso manual sobre datos validados.",
    schedule=None,
    start_date=datetime(2026, 1, 1),
    catchup=False,
    max_active_runs=1,
    max_active_tasks=1,
    tags=["minsa", "gold", "presentacion"],
) as dag:
    for source in KEYS:
        PythonOperator(
            task_id=f"publicar_{source}",
            python_callable=publish,
            op_args=[source],
            retries=1,
            retry_delay=timedelta(seconds=30),
            execution_timeout=timedelta(minutes=4),
        )
