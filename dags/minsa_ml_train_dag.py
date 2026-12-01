"""
minsa_ml_train_dag.py — Entrenamiento ML MINSA en AWS Batch (Fargate)
(SOLO manual, schedule=None).

El usuario lo dispara desde la UI de Airflow cuando decide reentrenar.
Flujo:
  1. Sensores S3 (mode=reschedule) verifican los Parquets de Silver.
  2. Lanza tareas en AWS Batch Fargate de forma asíncrona usando BatchOperator.
     Airflow solo actúa como orquestador, el cómputo (CPU/RAM) ocurre en Fargate.
       - anemia   (minsa-ml-train-anemia)
       - digemid  (minsa-ml-train-digemid)  
       - rcf      (minsa-ml-train-rcf)
  3. Los scripts de Fargate suben el modelo y metrics.json a S3.
  4. Notifica por SES con las métricas descargadas desde S3.
"""
import json
from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.empty import EmptyOperator
from airflow.operators.python import PythonOperator
from airflow.providers.amazon.aws.operators.batch import BatchOperator
from airflow.providers.amazon.aws.sensors.s3 import S3KeySensor

from alerts.email_alerts import enviar_alerta_ses_html
from ml_config import AWS_REGION, MODELS, S3_BUCKET, SES_RECIPIENT, SES_SENDER

def _notify_train_metrics(**context):
    """Email SES con las métricas descargadas desde S3."""
    import boto3

    s3 = boto3.client("s3", region_name=AWS_REGION)
    metrics = {}
    
    for m, cfg in MODELS.items():
        try:
            key = f"{cfg['model_prefix']}latest_metrics.json"
            response = s3.get_object(Bucket=S3_BUCKET, Key=key)
            data = json.loads(response["Body"].read().decode("utf-8"))
            metrics[m] = data
        except Exception as e:  # noqa: BLE001 -- dato opcional del resumen: leerlo mal no debe impedir el aviso
            print(f"No se pudieron leer métricas para {m}: {e}")
            metrics[m] = {"error": str(e)}

    def _fmt(m: str, d: dict) -> str:
        if "error" in d:
            return f"<tr><td style='padding:8px;border-bottom:1px solid #eee'>{m}</td><td colspan='3' style='color:red'>{d['error']}</td></tr>"
        
        job_name = d.get('job_name', 'N/A')
        model_key = d.get('model_key', 'N/A')
        
        # Extraer métricas específicas dependiendo del modelo
        metrics_str = ""
        if m == "anemia":
            metrics_str = f"Accuracy: {d.get('accuracy', 'N/A'):.4f}<br>F1 Macro: {d.get('f1_macro', 'N/A'):.4f}" if 'accuracy' in d else "N/A"
        elif m == "digemid":
            metrics_str = f"R²: {d.get('r2_score', 'N/A'):.4f}<br>RMSE: {d.get('rmse', 'N/A'):.4f}" if 'r2_score' in d else "N/A"
        elif m == "rcf":
            metrics_str = f"Filas: {d.get('filas_train', 'N/A')}<br>Features: {d.get('feature_dim', 'N/A')}"
            
        return (f"<tr><td style='padding:8px;border-bottom:1px solid #eee'>{m}</td>"
                f"<td style='padding:8px;border-bottom:1px solid #eee'><code>{job_name}</code></td>"
                f"<td style='padding:8px;border-bottom:1px solid #eee'>{metrics_str}</td>"
                f"<td style='padding:8px;border-bottom:1px solid #eee;font-size:0.9em;word-break:break-all'>{model_key}</td></tr>")

    filas = "".join(_fmt(m, d) for m, d in metrics.items())
    html = f"""<html><body style="font-family:Segoe UI,sans-serif;color:#333">
    <div style="max-width:800px;margin:auto;border-top:5px solid #28a745;
                box-shadow:0 4px 10px rgba(0,0,0,.08)">
      <div style="background:#003366;color:#fff;padding:18px;text-align:center">
        <h2 style="margin:0">MINSA — ENTRENAMIENTO ML COMPLETADO (FARGATE)</h2></div>
      <div style="padding:22px">
        <p>Los 3 modelos terminaron de entrenar en contenedores efímeros de AWS Batch. Métricas:</p>
        <table style="width:100%;border-collapse:collapse">
          <tr style="background:#f8f9fa">
            <th style="padding:8px;text-align:left">Modelo</th>
            <th style="padding:8px;text-align:left">Batch Job ID</th>
            <th style="padding:8px;text-align:left">Resultados</th>
            <th style="padding:8px;text-align:left">Model S3 URI</th>
          </tr>{filas}</table>
        <p style="margin-top:16px">Siguiente paso: disparar
           <b>minsa_ml_infer_dag</b> para generar predicciones frescas.</p>
      </div></body></html>"""

    boto3.client("ses", region_name=AWS_REGION).send_email(
        Source=SES_SENDER,
        Destination={"ToAddresses": [SES_RECIPIENT]},
        Message={"Subject": {"Data": "✅ [ML] Entrenamiento MINSA completado (Batch) — métricas",
                             "Charset": "UTF-8"},
                 "Body": {"Html": {"Data": html, "Charset": "UTF-8"}}})
    print("[ML-TRAIN] Notificación SES de métricas enviada")


# ── DAG ────────────────────────────────────────────────────────────────────────

default_args = {
    "owner": "data-engineering",
    "retries": 1,
    "retry_delay": timedelta(minutes=15),
    "depend_on_past": False,
    "on_failure_callback": enviar_alerta_ses_html,
}

with DAG(
    dag_id="minsa_ml_train_dag",
    description="ML MINSA — ENTRENAMIENTO manual en AWS Batch Fargate",
    schedule=None,               # SOLO manual, nunca automático
    start_date=datetime(2026, 1, 1),
    catchup=False,
    default_args=default_args,
    max_active_runs=1,
    tags=["minsa", "ml", "batch", "train"],
) as dag:

    start = EmptyOperator(task_id="start")

    wait_silver_anemia = S3KeySensor(
        task_id="s3_sensor_silver_anemia",
        bucket_name=S3_BUCKET,
        bucket_key=MODELS["anemia"]["silver_key"],
        timeout=7200, poke_interval=300, mode="reschedule",
    )
    wait_silver_stock = S3KeySensor(
        task_id="s3_sensor_silver_stock",
        bucket_name=S3_BUCKET,
        bucket_key=MODELS["digemid"]["silver_key"],
        timeout=7200, poke_interval=300, mode="reschedule",
    )

    # El paralelismo lo maneja AWS Batch Fargate sin afectar la memoria del EC2 de Airflow
    train_anemia = BatchOperator(
        task_id="train_anemia",
        job_name="minsa-ml-train-anemia-run",
        job_definition="minsa-ml-train-anemia",
        job_queue="minsa-silver-queue",
        aws_conn_id="aws_default",
        region_name=AWS_REGION,
    )
    
    # Modelo de riesgo de tamizaje (sin hemoglobina, ver train_anemia_risk_model.py).
    # Ya SÍ está en ml_config.MODELS, y eso es deliberado: infer_anemia lee de su
    # latest_metrics.json el umbral de decisión, así que la inferencia debe quedar
    # gateada por su existencia. Antes estaba fuera del dict y el DAG lo entrenaba
    # "a ciegas": sus predicciones nunca llegaban a nadie.
    train_anemia_risk = BatchOperator(
        task_id="train_anemia_risk",
        job_name="minsa-ml-train-anemia-risk-run",
        job_definition="minsa-ml-train-anemia-risk",
        job_queue="minsa-silver-queue",
        aws_conn_id="aws_default",
        region_name=AWS_REGION,
    )

    train_digemid = BatchOperator(
        task_id="train_digemid",
        job_name="minsa-ml-train-digemid-run",
        job_definition="minsa-ml-train-digemid",
        job_queue="minsa-silver-queue",
        aws_conn_id="aws_default",
        region_name=AWS_REGION,
    )
    
    train_rcf = BatchOperator(
        task_id="train_rcf",
        job_name="minsa-ml-train-rcf-run",
        job_definition="minsa-ml-train-rcf",
        job_queue="minsa-silver-queue",
        aws_conn_id="aws_default",
        region_name=AWS_REGION,
    )

    notify = PythonOperator(
        task_id="notify_train_metrics",
        python_callable=_notify_train_metrics
    )

    start >> [wait_silver_anemia, wait_silver_stock]
    wait_silver_anemia >> [train_anemia, train_anemia_risk]
    wait_silver_stock >> [train_digemid, train_rcf]

    [train_anemia, train_anemia_risk, train_digemid, train_rcf] >> notify
