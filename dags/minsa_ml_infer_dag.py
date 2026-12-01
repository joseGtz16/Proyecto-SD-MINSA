"""
minsa_ml_infer_dag.py — Inferencia batch ML MINSA (SOLO manual, schedule=None).

Se ejecuta DESPUÉS del entrenamiento, cuando el usuario quiere predicciones
frescas. Flujo:
  1. Verifica que existan modelos entrenados (.pkl en S3) para los 3 modelos.
  2. Lanza tareas de inferencia en AWS Batch Fargate (minsa-ml-infer-*).
     Cada tarea sube predicciones a S3 y un archivo metrics.json con el conteo.
  3. Carga a Redshift con src/03_gold/load_ml_results.py (ejecución local).
  4. Notifica por SES con el resumen de predicciones leídas desde S3.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta

import boto3

from airflow import DAG
from airflow.operators.empty import EmptyOperator
from airflow.operators.python import PythonOperator
from airflow.providers.amazon.aws.operators.batch import BatchOperator

from alerts.email_alerts import enviar_alerta_ses_html
from ml_config import AWS_REGION, GOLD_DIR, MODELS, S3_BUCKET, SES_RECIPIENT, SES_SENDER


def _check_models_exist(**_):
    """Verifica que existan modelos entrenados (.pkl en S3) ANTES de inferir."""
    s3 = boto3.client("s3", region_name=AWS_REGION)
    faltantes = []
    for model, cfg in MODELS.items():
        paginator = s3.get_paginator("list_objects_v2")
        found = any(
            obj["Key"].endswith(".pkl")
            for page in paginator.paginate(Bucket=S3_BUCKET, Prefix=cfg["model_prefix"])
            for obj in page.get("Contents", []))
        if not found:
            faltantes.append(f"{model} ({cfg['model_prefix']})")
    if faltantes:
        raise RuntimeError(
            "No hay modelos entrenados (.pkl) para: " + ", ".join(faltantes) +
            ". Ejecuta primero minsa_ml_train_dag desde la UI de Airflow.")
    print("[ML-INFER] Modelos entrenados verificados para los 3 modelos.")


def _load_predictions(**_):
    """Carga las predicciones de los 3 modelos a Redshift (load_ml_results.py)."""
    if GOLD_DIR not in sys.path:
        sys.path.insert(0, GOLD_DIR)
    import load_ml_results
    load_ml_results.main()


def _notify_infer_summary(**context):
    """Email SES con el resumen de predicciones leyendo metrics.json desde S3."""
    s3 = boto3.client("s3", region_name=AWS_REGION)
    resumen = {}
    
    # anemia_risk se entrena pero no tiene inferencia propia: infer_anemia lo
    # consume y añade riesgo_tamizaje_* a las predicciones de anemia. No tiene
    # metrics.json de inferencia, así que no se lista aquí.
    for m, cfg in MODELS.items():
        if "infer_script" not in cfg:
            continue
        try:
            key = f"gold/ml/predictions/{m}/output/metrics.json"
            response = s3.get_object(Bucket=S3_BUCKET, Key=key)
            data = json.loads(response["Body"].read().decode("utf-8"))
            resumen[m] = data
        except Exception as e:  # noqa: BLE001 -- dato opcional del resumen: leerlo mal no debe impedir el aviso
            print(f"No se pudieron leer métricas de inferencia para {m}: {e}")
            resumen[m] = {"filas": 0, "error": str(e)}

    filas = "".join(
        f"<tr><td style='padding:8px;border-bottom:1px solid #eee'>{m}</td>"
        f"<td style='padding:8px;border-bottom:1px solid #eee'><b>{d.get('filas', 0):,}</b></td></tr>"
        for m, d in resumen.items())
        
    html = f"""<html><body style="font-family:Segoe UI,sans-serif;color:#333">
    <div style="max-width:640px;margin:auto;border-top:5px solid #28a745;
                box-shadow:0 4px 10px rgba(0,0,0,.08)">
      <div style="background:#003366;color:#fff;padding:18px;text-align:center">
        <h2 style="margin:0">MINSA — INFERENCIA ML COMPLETADA (FARGATE)</h2></div>
      <div style="padding:22px">
        <p>Predicciones generadas y cargadas en Redshift (tablas
        <code>pred_anemia</code>, <code>pred_cobertura</code> y <code>pred_anomalias</code>):</p>
        <table style="width:100%;border-collapse:collapse">
          <tr style="background:#f8f9fa"><th style="padding:8px;text-align:left">Modelo</th>
          <th style="padding:8px;text-align:left">Predicciones</th></tr>{filas}</table>
      </div></body></html>"""
      
    boto3.client("ses", region_name=AWS_REGION).send_email(
        Source=SES_SENDER,
        Destination={"ToAddresses": [SES_RECIPIENT]},
        Message={"Subject": {"Data": "✅ [ML] Inferencia MINSA completada (Batch) — resumen",
                             "Charset": "UTF-8"},
                 "Body": {"Html": {"Data": html, "Charset": "UTF-8"}}})
    print(f"[ML-INFER] Resumen SES enviado: {resumen}")


# ── DAG ────────────────────────────────────────────────────────────────────────

default_args = {
    "owner": "data-engineering",
    "retries": 1,
    "retry_delay": timedelta(minutes=15),
    "depend_on_past": False,
    "on_failure_callback": enviar_alerta_ses_html,
}

with DAG(
    dag_id="minsa_ml_infer_dag",
    description="ML MINSA — INFERENCIA en AWS Batch (3 modelos + carga a Redshift)",
    schedule=None,               # SOLO manual
    start_date=datetime(2026, 1, 1),
    catchup=False,
    default_args=default_args,
    max_active_runs=1,
    tags=["minsa", "ml", "batch", "inference"],
) as dag:

    start = EmptyOperator(task_id="start")

    check_models = PythonOperator(task_id="check_trained_models",
                                  python_callable=_check_models_exist)

    infer_anemia = BatchOperator(
        task_id="infer_anemia",
        job_name="minsa-ml-infer-anemia-run",
        job_definition="minsa-ml-infer-anemia",
        job_queue="minsa-silver-queue",
        aws_conn_id="aws_default",
        region_name=AWS_REGION,
    )
    
    infer_digemid = BatchOperator(
        task_id="infer_digemid",
        job_name="minsa-ml-infer-digemid-run",
        job_definition="minsa-ml-infer-digemid",
        job_queue="minsa-silver-queue",
        aws_conn_id="aws_default",
        region_name=AWS_REGION,
    )
    
    infer_rcf = BatchOperator(
        task_id="infer_rcf",
        job_name="minsa-ml-infer-rcf-run",
        job_definition="minsa-ml-infer-rcf",
        job_queue="minsa-silver-queue",
        aws_conn_id="aws_default",
        region_name=AWS_REGION,
    )

    load_preds = PythonOperator(task_id="load_predictions",
                                python_callable=_load_predictions)
    
    notify = PythonOperator(task_id="notify_infer_summary",
                            python_callable=_notify_infer_summary)

    start >> check_models >> [infer_anemia, infer_digemid, infer_rcf] >> load_preds >> notify

