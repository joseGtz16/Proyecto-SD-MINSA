"""
ml_config.py — Configuración compartida de la capa ML (train + infer DAGs).

Fuente única de verdad de los modelos, todos scikit-learn entrenados e inferidos
en AWS Batch/Fargate con la misma imagen que Airflow (sin SageMaker):

  1. anemia       — HistGradientBoostingClassifier  severidad (dx_anemia)
                    SIN hemoglobina: esa feature derivaba el target por fórmula OMS.
  2. anemia_risk  — HistGradientBoostingClassifier  riesgo de tamizaje (es_anemia)
                    El modelo predictivo honesto. Antes estaba implementado pero
                    NO listado aquí, así que el DAG nunca lo entrenaba y sus
                    predicciones (riesgo_tamizaje_*) salían siempre vacías.
  3. digemid      — HistGradientBoostingRegressor   PRONÓSTICO de cobertura a t+1
                    (antes predecía el mismo mes a partir de stock/cpa = fuga).
  4. rcf          — IsolationForest                 anomaly_score (no supervisado)

anemia_risk no tiene infer propio: sus predicciones las produce infer_anemia.py
como columnas adicionales del mismo CSV (riesgo_tamizaje_pred/prob).
"""
import os

S3_BUCKET = os.getenv("S3_BUCKET", "")
AWS_REGION = os.getenv("AWS_DEFAULT_REGION", "us-east-1")
SES_SENDER = os.getenv("SES_SENDER", "remitente-verificado@example.com")
SES_RECIPIENT = os.getenv("SES_RECIPIENT", "destinatario@example.com")

GOLD_DIR = "/opt/airflow/src/03_gold"

MODELS = {
    "anemia": {
        "silver_key":    "silver/sien_his/atenciones_anemia.parquet",
        "model_prefix":  "models/anemia/",
        "pred_prefix":   "gold/ml/predictions/anemia/",
        "train_script":  "train_anemia_model",
        "infer_script":  "infer_anemia",
    },
    "anemia_risk": {
        "silver_key":    "silver/sien_his/atenciones_anemia.parquet",
        "model_prefix":  "models/anemia_risk/",
        # Sin pred_prefix/infer_script propios: infer_anemia lo consume y añade
        # riesgo_tamizaje_pred/prob a las predicciones de anemia. Debe entrenarse
        # ANTES que infer_anemia.
        "train_script":  "train_anemia_risk_model",
    },
    "digemid": {
        "silver_key":    "silver/digemid/stock_medicamentos.parquet",
        "model_prefix":  "models/digemid/",
        "pred_prefix":   "gold/ml/predictions/digemid/",
        "train_script":  "train_digemid_model",
        "infer_script":  "infer_digemid",
    },
    "rcf": {
        "silver_key":    "silver/digemid/stock_medicamentos.parquet",
        "model_prefix":  "models/rcf/",
        "pred_prefix":   "gold/ml/predictions/rcf/",
        "train_script":  "train_anomaly_model",
        "infer_script":  "infer_anomaly",
    },
}
