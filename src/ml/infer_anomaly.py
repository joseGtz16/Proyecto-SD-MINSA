#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
infer_anomaly.py — Inferencia batch del Modelo 3 (anomalías de stock).

Descarga el IsolationForest y los encoders más recientes de S3, aplica el
encoding determinista y predice el anomaly_score. Incluye departamento y
establecimiento directamente desde Silver.
"""
from __future__ import annotations

import gc
import json
import os


from _ml_common import BUCKET, download_silver_parquet, jlog, load_model_from_s3, s3
from train_anomaly_model import SILVER_KEY, build_encoders, prepare_features

MODEL_PREFIX = "models/rcf/"
OUT_PREFIX = "gold/ml/predictions/rcf/"


def _umbral() -> float:
    """Umbral de anomalía, en orden de preferencia:
      1. El que derivó el ENTRENAMIENTO del percentil de sus propios scores
         (models/rcf/latest_metrics.json -> umbral_decision).
      2. ANOMALY_SCORE_THRESHOLD del entorno, como respaldo.

    Antes era solo (2), y esa constante estaba partida en dos: 0.1 en el código y
    3.0 en Terraform y en el dashboard. Con 3.0 no se marcaba NUNCA nada, porque
    el score real de IsolationForest no pasa de ~0.13.
    """
    try:
        obj = s3().get_object(Bucket=BUCKET, Key=f"{MODEL_PREFIX}latest_metrics.json")
        umbral = float(json.loads(obj["Body"].read())["umbral_decision"])
        jlog(f"Umbral leído del entrenamiento: {umbral:.6f}", source="ML-RCF-INFER")
        return umbral
    except Exception as exc:  # noqa: BLE001
        respaldo = float(os.getenv("ANOMALY_SCORE_THRESHOLD", "0.1"))
        jlog(f"Sin umbral_decision en metrics ({exc}); se usa el de entorno: {respaldo}",
             source="ML-RCF-INFER", level="WARNING")
        return respaldo


def _latest_version(bucket: str, prefix: str) -> str:
    paginator = s3().get_paginator("list_objects_v2")
    keys = [obj["Key"] for page in paginator.paginate(Bucket=bucket, Prefix=prefix)
            for obj in page.get("Contents", []) if obj["Key"].endswith(".tar.gz") or obj["Key"].endswith(".pkl")]
    if not keys:
        raise RuntimeError(
            f"No hay modelos (.tar.gz o .pkl) en s3://{bucket}/{prefix}. "
            "Ejecuta primero minsa_ml_train_dag desde la UI de Airflow.")
    latest = max(keys, key=lambda k: k[len(prefix):].strip("/").split("/")[0])
    return latest[len(prefix):].strip("/").split("/")[0]


def _load_encoders() -> dict:
    # Si el modelo se cargó desde un .tar.gz, load_model_from_s3 ya lo extrajo
    # a /tmp/extracted_model. En producción el modelo se sube como .pkl plano
    # (train_anomaly_model.py), así que esa ruta nunca existe: se descarga el
    # encoders.json hermano directo de S3 en vez de caer al fallback que
    # regenera encoders desde el batch de inferencia actual (eso desalinea
    # los índices de label-encoding respecto a lo que aprendió el modelo).
    enc_path = "/tmp/extracted_model/encoders.json"
    if os.path.exists(enc_path):
        with open(enc_path, "r", encoding="utf-8") as f:
            return json.load(f)
    local = "/tmp/downloaded_encoders.json"
    s3().download_file(BUCKET, f"{MODEL_PREFIX}encoders.json", local)
    with open(local, "r", encoding="utf-8") as f:
        return json.load(f)


def main() -> dict:
    _latest_version(BUCKET, MODEL_PREFIX)   # falla con un mensaje claro si aún no hay modelo entrenado
    from _ml_common import get_latest_model_key
    model_key = get_latest_model_key(BUCKET, MODEL_PREFIX)
    jlog(f"Inferencia de anomalías con modelo {model_key}", source="ML-RCF-INFER")
    model = load_model_from_s3(BUCKET, model_key)

    df = download_silver_parquet(SILVER_KEY, "/tmp/rcf_infer.parquet")
    try:
        encoders = _load_encoders()
    except (OSError, ValueError):
        jlog("encoders.json no encontrado — regenerando determinista",
             source="ML-RCF-INFER", level="WARNING")
        encoders = build_encoders(df)
    feats = prepare_features(df, encoders)

    # Claves de negocio directamente desde Silver
    keys = df[["codigo_renipress", "periodo", "codigo_med"]].copy()
    keys["periodo"] = keys["periodo"].astype(str).str[:6]
    keys["departamento"] = df["departamento"].astype(str).fillna("DESCONOCIDO")
    keys["establecimiento"] = df["establecimiento"].astype(str).fillna("DESCONOCIDO")

    umbral = _umbral()
    anomaly_score = -1 * model.decision_function(feats)
    es_anomalia = anomaly_score > umbral

    resultados = keys.reset_index(drop=True).copy()
    resultados["anomaly_score"] = anomaly_score
    resultados["es_anomalia"] = es_anomalia

    pred_local = "/tmp/rcf_predictions.csv"
    resultados.to_csv(pred_local, index=False)
    s3().upload_file(pred_local, BUCKET, f"{OUT_PREFIX}output/predictions.csv")
    jlog(f"Predicciones de anomalías subidas ({len(resultados):,} filas)",
         source="ML-RCF-INFER")

    metrics = {"modelo": "rcf", "filas": len(resultados), "model_key": model_key,
               "umbral": umbral, "anomalias": int(es_anomalia.sum())}
    metrics_file = "/tmp/metrics.json"
    with open(metrics_file, "w") as f:
        json.dump(metrics, f)
    s3().upload_file(metrics_file, BUCKET, f"{OUT_PREFIX}output/metrics.json")

    del df, feats, keys, anomaly_score, es_anomalia, resultados, model
    gc.collect()

    return metrics


if __name__ == "__main__":
    main()
