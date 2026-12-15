#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
train_anomaly_model.py — Modelo 3: detección de anomalías en stock de medicamentos.

IsolationForest (sklearn) entrenado dentro del contenedor de Airflow.
Incluye validación con score_samples() y análisis de distribución.

  Fuente:   s3://<bucket>/silver/digemid/stock_medicamentos.parquet
  Features: consumo_total, stock_total, cpa, precio_unitario, mes,
            departamento (label-encoded), codigo_med (label-encoded)
  Output:   anomaly_score por registro (en inferencia).
"""
import argparse
import gc
import json
import os

import boto3
import joblib
import numpy as np
import pandas as pd
from _ml_common import version_tag
from sklearn.ensemble import IsolationForest

# Configuración AWS
S3_BUCKET = os.environ.get("S3_BUCKET")
AWS_REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")
SILVER_KEY = "silver/digemid/stock_medicamentos.parquet"
MODEL_PREFIX = "models/rcf"

NUMERIC_FEATURES = ["consumo_total", "stock_total", "cpa", "precio_unitario"]
CAT_FEATURES = ["departamento", "codigo_med"]          # label-encoded
FEATURES = NUMERIC_FEATURES + ["mes"] + [f"{c}_enc" for c in CAT_FEATURES]

def jlog(message, source="ML-RCF", **kw):
    print(json.dumps({"source": source, "message": message, **kw},
                     ensure_ascii=False, default=str), flush=True)

def build_encoders(df) -> dict:
    return {
        col: {val: idx for idx, val in enumerate(sorted(df[col].astype(str).unique()))}
        for col in CAT_FEATURES
    }

def prepare_features(df, encoders: dict):
    required = NUMERIC_FEATURES + CAT_FEATURES + ["periodo"]
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise ValueError(f"Columnas faltantes en {SILVER_KEY}: {missing}")
    out = df.copy()
    out["mes"] = out["periodo"].astype(str).str[4:6].astype(int)
    for col in CAT_FEATURES:
        mapping = encoders[col]
        out[f"{col}_enc"] = out[col].astype(str).map(mapping).fillna(-1).astype(int)
    feats = out[FEATURES].fillna(0.0)
    return feats

def main(args):
    jlog("Entrenando IsolationForest en AWS Batch",
         n_estimators=args.n_estimators, contamination=args.contamination)

    if not S3_BUCKET:
        raise ValueError("La variable de entorno S3_BUCKET no está definida.")

    s3 = boto3.client("s3", region_name=AWS_REGION)
    local_parquet = "/tmp/stock_medicamentos.parquet"

    jlog(f"Descargando {SILVER_KEY} de S3...")
    s3.download_file(S3_BUCKET, SILVER_KEY, local_parquet)

    df = pd.read_parquet(local_parquet)

    encoders = build_encoders(df)
    feats = prepare_features(df, encoders)

    local_enc = "/tmp/encoders.json"
    with open(local_enc, "w", encoding="utf-8") as f:
        json.dump(encoders, f, ensure_ascii=False)

    enc_s3_key = f"{MODEL_PREFIX}/encoders.json"
    s3.upload_file(local_enc, S3_BUCKET, enc_s3_key)
    jlog(f"Encoders subidos a s3://{S3_BUCKET}/{enc_s3_key}")

    version = version_tag()
    s3.upload_file(local_enc, S3_BUCKET, f"{MODEL_PREFIX}/{version}/encoders.json")

    model = IsolationForest(
        n_estimators=args.n_estimators,
        contamination=args.contamination,
        max_samples=args.max_samples,
        n_jobs=-1,
        random_state=42,
    )
    model.fit(feats)

    scores = -1 * model.decision_function(feats)
    score_p95 = float(np.percentile(scores, 95))
    score_p99 = float(np.percentile(scores, 99))

    # ── Umbral DERIVADO de los datos, no una constante mágica ──
    # Antes el umbral era un 0.1 hardcodeado aquí y un 3.0 en Terraform y en el
    # dashboard (con 3.0 no se marcaba NADA, porque el score real no pasa de ~0.13).
    # Ahora sale del percentil de la distribución de scores del propio
    # entrenamiento, se persiste en metrics.json, y lo leen inferencia y app.
    umbral = float(np.percentile(scores, args.percentil_umbral))
    n_anomalias = int((scores > umbral).sum())
    jlog("Umbral derivado de la distribución de scores",
         percentil=args.percentil_umbral, umbral=round(umbral, 6),
         n_anomalias=n_anomalias,
         pct_anomalias=round(100 * n_anomalias / len(feats), 2),
         score_p95=score_p95, score_p99=score_p99,
         score_mean=float(np.mean(scores)), score_std=float(np.std(scores)))

    # ── Evaluación honesta: recall sobre anomalías SINTÉTICAS inyectadas ──
    # IsolationForest es no supervisado: no hay ground truth, así que "5% de los
    # puntos superaron el umbral" no valida nada (es la contamination que fijamos).
    # Se inyectan outliers construidos a propósito (stock/consumo extremos) y se
    # mide cuántos detecta. Eso sí es un número.
    rng = np.random.default_rng(42)
    n_sint = min(len(feats), max(50, len(feats) // 200))
    sinteticas = feats.sample(n_sint, random_state=42).copy()
    for col in ["stock_total", "consumo_total", "cpa"]:
        if col in sinteticas.columns:
            factor = rng.choice([0.0, 50.0, 200.0], size=n_sint)
            sinteticas[col] = sinteticas[col].to_numpy() * factor
    scores_sint = -1 * model.decision_function(sinteticas)
    recall_sintetico = float((scores_sint > umbral).mean())
    jlog("Validación con anomalías sintéticas inyectadas",
         n_sinteticas=n_sint, recall_sintetico=round(recall_sintetico, 4),
         interpretacion=("detecta bien los outliers extremos" if recall_sintetico >= 0.8
                         else "AVISO: se le escapan outliers evidentes, revisar features"))

    # El artefacto conserva la decisión de su propia corrida aunque cambie latest_metrics.
    model.umbral_decision_ = umbral
    model.minsa_encoders_ = encoders
    local_model = "/tmp/modelo.pkl"
    joblib.dump(model, local_model)

    model_s3_key = f"{MODEL_PREFIX}/modelo.pkl"
    s3.upload_file(local_model, S3_BUCKET, model_s3_key)

    # Copia versionada por fecha (no reemplaza la key plana de arriba, que
    # sigue siendo la que usa get_latest_model_key para servir inferencia).
    versioned_model_key = f"{MODEL_PREFIX}/{version}/modelo.pkl"
    s3.upload_file(local_model, S3_BUCKET, versioned_model_key)
    jlog(f"Copia versionada subida a s3://{S3_BUCKET}/{versioned_model_key}")

    metrics = {
        "modelo": "rcf",
        "filas_train": len(feats),
        "feature_dim": len(FEATURES),
        # Lo consumen infer_anomaly.py, la Lambda y el dashboard: fuente única
        # de verdad del umbral, en vez de la constante 0.1-vs-3.0 de antes.
        "umbral_decision": umbral,
        "percentil_umbral": args.percentil_umbral,
        "n_anomalias": n_anomalias,
        "pct_anomalias": round(100 * n_anomalias / len(feats), 2),
        "recall_sintetico": recall_sintetico,
        "score_p95": score_p95,
        "score_p99": score_p99,
        "job_name": os.environ.get("AWS_BATCH_JOB_ID", "local"),
        "model_key": f"s3://{S3_BUCKET}/{model_s3_key}"
    }
    jlog("Entrenamiento RCF completado", **metrics)

    local_metrics = "/tmp/metrics.json"
    with open(local_metrics, "w") as f:
        json.dump(metrics, f)

    metrics_s3_key = f"{MODEL_PREFIX}/latest_metrics.json"
    s3.upload_file(local_metrics, S3_BUCKET, metrics_s3_key)
    s3.upload_file(local_metrics, S3_BUCKET, f"{MODEL_PREFIX}/{version}/metrics.json")

    del df, feats, encoders, model
    gc.collect()

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--n_estimators", type=int, default=200)
    parser.add_argument("--contamination", type=float, default=0.05)
    parser.add_argument("--max_samples", type=int, default=256)
    parser.add_argument("--percentil_umbral", type=float, default=99.0,
                        help="Percentil de la distribución de scores que define el "
                             "umbral de anomalía (99 = el 1%% más extremo).")

    args, _ = parser.parse_known_args()
    main(args)
