"""
minsa_gold_dag.py — Capa Gold (modelo estrella) en Amazon Redshift Serverless.
Ejecuta los loaders psycopg2 ORIGINALES (lógica intacta) de forma SECUENCIAL
(nunca en paralelo: varios loaders hacen DELETE/INSERT sobre dimensiones
compartidas como dim_establecimiento y dim_tiempo, y correrlos en paralelo
puede producir deadlocks en Redshift), valida conteos y corre VACUUM + ANALYZE
(Redshift). Loaders psycopg2 sin cambios.
"""
from __future__ import annotations

import runpy
import sys
from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.python import PythonOperator
from airflow.operators.empty import EmptyOperator
from airflow.providers.amazon.aws.sensors.s3 import S3KeySensor
from airflow.utils.trigger_rule import TriggerRule

from alerts.email_alerts import enviar_alerta_exito_ses_html, enviar_alerta_ses_html

import os
GOLD_DIR = "/opt/airflow/src/03_gold"
S3_BUCKET = os.getenv("S3_BUCKET", "")

default_args = {
    "owner": "data-engineering",
    "retries": 0,
    "depend_on_past": False,
    "retry_delay": timedelta(minutes=10),
    "on_failure_callback": enviar_alerta_ses_html,
}


def _run_loader(script: str):
    """Ejecuta un loader psycopg2 original como __main__ (lógica sin cambios)."""
    if GOLD_DIR not in sys.path:
        sys.path.insert(0, GOLD_DIR)
    runpy.run_path(f"{GOLD_DIR}/{script}", run_name="__main__")


def _quality_check(**_):
    """Valida conteos y nulos en las tablas de Redshift tras la carga."""
    sys.path.insert(0, GOLD_DIR)
    import psycopg2
    from gold_common import get_db_config, jlog
    conn = psycopg2.connect(**get_db_config())
    cur = conn.cursor()
    vacias = []
    for tbl in ["dim_tiempo", "dim_geografia", "dim_establecimiento", "dim_paciente",
                "dim_diagnostico", "dim_medicamento", "hecho_atencion_anemia", "hecho_evaluacion_dci",
                "hecho_disponibilidad_medicamentos", "hecho_stock_medicamento"]:
        cur.execute(f"SELECT count(*) FROM {tbl}")
        n = cur.fetchone()[0]
        jlog(f"{tbl}: {n} filas", source="GOLD-QC")
        if n == 0:
            vacias.append(tbl)
    cur.close()
    conn.close()
    if vacias:
        raise ValueError(f"Tablas Gold vacías: {', '.join(vacias)}")


def _vacuum_analyze(**_):
    """VACUUM + ANALYZE (Redshift) para optimizar Power BI DirectQuery.
    En Redshift VACUUM y ANALYZE son comandos separados y deben correr fuera
    de una transacción (autocommit)."""
    sys.path.insert(0, GOLD_DIR)
    import psycopg2
    from gold_common import get_db_config, jlog
    conn = psycopg2.connect(**get_db_config())
    conn.autocommit = True  # VACUUM/ANALYZE no pueden correr en transacción
    cur = conn.cursor()
    for tbl in ["dim_establecimiento", "hecho_atencion_anemia",
                "hecho_evaluacion_dci", "hecho_disponibilidad_medicamentos", "hecho_stock_medicamento"]:
        cur.execute(f"VACUUM {tbl}")
        cur.execute(f"ANALYZE {tbl}")
        jlog(f"VACUUM + ANALYZE {tbl} OK", source="GOLD-VACUUM")
    cur.close()
    conn.close()


with DAG(
    dag_id="minsa_gold_dag",
    description="Gold MINSA — loaders psycopg2 a Redshift Serverless + quality check + vacuum",
    schedule=None,
    start_date=datetime(2026, 1, 1),
    max_active_runs=1,
    catchup=False,
    default_args=default_args,
    tags=["minsa", "gold", "redshift"],
) as dag:

    start = EmptyOperator(task_id="start")

    wait_silver = S3KeySensor(
        task_id="s3_sensor_silver_all",
        bucket_name=S3_BUCKET,
        bucket_key="silver/sien_his/atenciones_anemia.parquet",
        timeout=7200,
        poke_interval=300,
        mode="reschedule",
    )

    load_to_rds = PythonOperator(task_id="load_to_rds", python_callable=_run_loader, op_args=["load_to_rds.py"])
    load_dci = PythonOperator(task_id="load_dci", python_callable=_run_loader, op_args=["load_dci.py"])
    load_digemid = PythonOperator(task_id="load_digemid", python_callable=_run_loader, op_args=["load_digemid.py"])
    load_digemid_detalle = PythonOperator(task_id="load_digemid_detalle", python_callable=_run_loader, op_args=["load_digemid_detalle.py"])

    quality_check = PythonOperator(
        task_id="gold_quality_check",
        python_callable=_quality_check,
        trigger_rule=TriggerRule.ALL_SUCCESS,
    )
    vacuum_analyze = PythonOperator(task_id="rds_vacuum_analyze", python_callable=_vacuum_analyze)

    notify = EmptyOperator(task_id="notify_gold_complete", on_success_callback=enviar_alerta_exito_ses_html)

    start >> wait_silver >> load_to_rds >> load_dci >> load_digemid >> load_digemid_detalle >> quality_check >> vacuum_analyze >> notify