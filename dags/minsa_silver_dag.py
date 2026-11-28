"""
minsa_silver_dag.py — Capa Silver (limpieza) en AWS Batch + Fargate.
Espera los datos de Bronze en S3 (S3KeySensor) y lanza 5 jobs de Batch (uno por
fuente) que ejecutan python /opt/airflow/src/02_silver/silver_<source>.py dentro
de la MISMA imagen Docker de ECR que usa Airflow. El Quality Gate (Great
Expectations) está embebido en cada script: si no se supera el umbral, el proceso
aborta (exit 1) y la tarea falla. Schedule independiente: 05:00 UTC.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta

from airflow import DAG
from airflow.providers.amazon.aws.operators.batch import BatchOperator
from airflow.providers.amazon.aws.sensors.s3 import S3KeySensor
from airflow.operators.empty import EmptyOperator

from alerts.email_alerts import enviar_alerta_exito_ses_html, enviar_alerta_ses_html

S3_BUCKET = os.getenv("S3_BUCKET", "")
AWS_REGION = os.getenv("AWS_DEFAULT_REGION", "us-east-1")

# Memoria/CPU por fuente. Los dos jobs pesados:
#   - "his": SIEN-HIS               -> 4 vCPU / 30 GB
#   - "digemid_detalle": parsea los 160 Excel de DIGEMID (9 GB, ~1.3 s/MB con
#     openpyxl). El script paraleliza el parseo con un Pool de procesos.
#
# TOPE DE 4 vCPU, no 8: con 8 el job se queda colgado en RUNNABLE para siempre.
# La cuota "Fargate On-Demand vCPU" de esta cuenta no llega a 8, y Batch no avisa
# —el job no falla, simplemente nunca se coloca y no hay statusReason—. Fargate
# solo admite 1/2/4/8/16 vCPU, así que 4 es el máximo utilizable aquí. Es además
# lo que ya usa "his" con éxito. Si algún día se sube la cuota, esto puede volver
# a 8 (y el backfill bajaría de ~50 min a ~30).
VCPU = {"his": "4", "dci": "2", "reni": "2", "digemid": "2", "digemid_detalle": "4"}
MEM = {"his": "30720", "dci": "8192", "reni": "8192", "digemid": "8192", "digemid_detalle": "30720"}

# Sin DIGEMID_PERIODOS=all, silver_digemid_detalle solo se queda con el ÚLTIMO
# periodo de cada región: una foto de un mes, sin serie temporal. Así era imposible
# entrenar el pronóstico de cobertura a t+1. Con "all" construye el panel completo
# (EESS x medicamento x mes) sobre los 26 periodos que ya hay en Bronze.
ENV_EXTRA = {
    "digemid_detalle": [
        {"name": "DIGEMID_PERIODOS", "value": os.getenv("DIGEMID_PERIODOS", "all")},
        # Un worker por vCPU disponible.
        {"name": "DIGEMID_WORKERS", "value": os.getenv("DIGEMID_WORKERS", "4")},
    ],
}

default_args = {
    "owner": "data-engineering",
    "retries": 0,
    "retry_delay": timedelta(minutes=5),
    "depend_on_past": False,
    "on_failure_callback": enviar_alerta_ses_html,
}

with DAG(
    dag_id="minsa_silver_dag",
    description="Silver MINSA — limpieza en AWS Batch+Fargate con Quality Gate (GE)",
    schedule=None,
    start_date=datetime(2026, 1, 1),
    catchup=False,
    max_active_runs=1,
    default_args=default_args,
    tags=["minsa", "silver", "batch", "fargate", "great-expectations"],
) as dag:

    # Sensor: esperar a que Bronze haya dejado insumos en S3 (prefijo SIEN-HIS).
    wait_bronze = S3KeySensor(
        task_id="wait_bronze_sien_his",
        bucket_name=S3_BUCKET,
        bucket_key="bronze/sien_his/*",
        wildcard_match=True,
        timeout=60 * 60,
        poke_interval=120,
        mode="reschedule",
    )

    jobs = {}
    for key in ["his", "dci", "reni", "digemid", "digemid_detalle"]:
        overrides = {
            "resourceRequirements": [
                {"type": "VCPU", "value": VCPU[key]},
                {"type": "MEMORY", "value": MEM[key]},
            ]
        }
        if key in ENV_EXTRA:
            overrides["environment"] = ENV_EXTRA[key]

        jobs[key] = BatchOperator(
            task_id=f"silver_{key}",
            job_name=f"minsa-silver-{key}",
            job_definition=f"minsa-silver-{key}",
            job_queue="minsa-silver-queue",
            overrides=overrides,
            aws_conn_id="aws_default",
            region_name=AWS_REGION,
        )

    silver_done = EmptyOperator(
        task_id="silver_done",
        on_success_callback=enviar_alerta_exito_ses_html,
    )

    wait_bronze >> [jobs["his"], jobs["dci"], jobs["reni"], jobs["digemid"], jobs["digemid_detalle"]] >> silver_done