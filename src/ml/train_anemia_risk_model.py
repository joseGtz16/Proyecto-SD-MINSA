#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
train_anemia_risk_model.py — Modelo de RIESGO de anemia (tamizaje).

Este es el modelo predictivo honesto del proyecto: NO usa hemoglobina ni
hbc_corregida, así que no puede copiar la fórmula OMS de la que sale el
diagnóstico. Predice `es_anemia` a partir de lo que se conoce ANTES de tomar la
muestra: demografía, altitud y programas sociales/sanitarios.

Responde la pregunta de negocio real: **¿a qué niños priorizamos para tamizaje
y suplementación, con recursos limitados?**

QUÉ CAMBIÓ
──────────
La versión anterior ya era limpia, pero era inservible en la práctica:
reportaba roc_auc = 0.7399 (razonable) pero decidía con el umbral por defecto de
0.5, lo que daba **recall = 0.304**: encontraba 3 de cada 10 niños con anemia.
Como herramienta de tamizaje eso no sirve — el costo de no detectar a un niño
anémico es muchísimo mayor que el de tamizar a uno sano de más.

Ahora:
  * El umbral de decisión se ELIGE en validación para alcanzar un recall objetivo
    (por defecto 80%), y se reporta la precisión que se paga a ese recall.
    El umbral se persiste en metrics.json y lo consume infer_anemia.py.
  * Se reporta LIFT @ decil superior: "tamizando el 10% de mayor riesgo
    encontramos N veces más casos que tamizando al azar". Esa es la cifra que
    justifica un presupuesto, no el accuracy.
  * Las probabilidades se calibran, para que el "Nivel de Certeza" que ve el
    usuario en el dashboard signifique de verdad una probabilidad.

  Features: edad_meses, altitud_msnm, mes, tiene_juntos, tiene_sis,
            tiene_qaliwarma, tuvo_cred, recibio_hierro, recibio_consejeria,
            sexo, categoria, distrito
  Target:   es_anemia (booleano)
"""
from __future__ import annotations

import argparse
import gc
import json
import os

import boto3
import joblib
import numpy as np
import pandas as pd
from _ml_common import version_tag
from sklearn.calibration import CalibratedClassifierCV
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import (accuracy_score, average_precision_score,
                             classification_report, f1_score,
                             precision_recall_curve, roc_auc_score)
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import TargetEncoder
from train_anemia_model import SILVER_KEY

S3_BUCKET = os.environ.get("S3_BUCKET")
AWS_REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")
MODEL_PREFIX = "models/anemia_risk"

NUMERIC_FEATURES = ["edad_meses", "altitud_msnm", "mes",
                    "tiene_juntos", "tiene_sis", "tiene_qaliwarma",
                    "tuvo_cred"]
CAT_FEATURES = ["sexo", "categoria", "distrito"]
FEATURES = NUMERIC_FEATURES + CAT_FEATURES
TARGET = "es_anemia"

# En tamizaje, un falso negativo (niño anémico que no detectamos) cuesta mucho más
# que un falso positivo (niño sano al que tamizamos de más).
RECALL_OBJETIVO = float(os.getenv("ANEMIA_RECALL_OBJETIVO", "0.80"))


def jlog(message, source="ML-ANEMIA-RISK", **kw):
    print(json.dumps({"source": source, "message": message, **kw},
                     ensure_ascii=False, default=str), flush=True)


def _build_pipeline() -> CalibratedClassifierCV:
    # TargetEncoder en vez de las categorías nativas de HistGradientBoosting:
    # `distrito` tiene 263 valores distintos y el soporte nativo topa en 255.
    # TargetEncoder hace cross-fitting interno, así que no filtra el target.
    pre = ColumnTransformer([
        ("num", "passthrough", NUMERIC_FEATURES),
        ("cat", TargetEncoder(smooth="auto", random_state=42), CAT_FEATURES),
    ])
    clf = HistGradientBoostingClassifier(random_state=42)
    # Cada partición aprende su propio TargetEncoder sin ver las etiquetas de calibración.
    base = Pipeline([("preprocessor", pre), ("model", clf)])
    return CalibratedClassifierCV(base, method="isotonic", cv=3)


def _umbral_para_recall(y_true, y_score, objetivo: float) -> tuple[float, float, float]:
    """Umbral más exigente que aún alcanza `objetivo` de recall.
    Devuelve (umbral, precision, recall)."""
    if not 0 < objetivo <= 1:
        raise ValueError("El recall objetivo debe estar en (0, 1].")
    prec, rec, umbrales = precision_recall_curve(y_true, y_score)
    # precision_recall_curve devuelve len(umbrales) = len(prec) - 1
    validos = np.where(rec[:-1] >= objetivo)[0]
    if len(validos) == 0:
        return 0.5, float(prec[0]), float(rec[0])
    i = validos[np.argmax(prec[validos])]     # el de mayor precisión entre los que cumplen
    return float(umbrales[i]), float(prec[i]), float(rec[i])


def _lift_por_decil(y_true, y_score) -> dict:
    """Cuántas veces más casos encuentro tamizando el top-k% por riesgo vs al azar.
    Es la métrica que traduce el modelo a decisión operativa."""
    n = len(y_score)
    prevalencia = float(np.mean(y_true))
    orden = np.argsort(-np.asarray(y_score))
    y = np.asarray(y_true)[orden]
    out = {}
    for pct in (10, 20, 30):
        k = max(1, int(n * pct / 100))
        tasa_k = float(np.mean(y[:k]))
        out[f"lift_top{pct}pct"] = round(tasa_k / prevalencia, 3) if prevalencia else 0.0
        out[f"tasa_top{pct}pct"] = round(tasa_k, 4)
        out[f"casos_capturados_top{pct}pct"] = round(float(y[:k].sum() / y.sum()), 4)
    out["prevalencia"] = round(prevalencia, 4)
    return out


def main(args):
    if not S3_BUCKET:
        raise ValueError("La variable de entorno S3_BUCKET no está definida.")

    s3 = boto3.client("s3", region_name=AWS_REGION)
    local_parquet = "/tmp/atenciones_anemia_risk.parquet"
    jlog(f"Descargando {SILVER_KEY} de S3...")
    s3.download_file(S3_BUCKET, SILVER_KEY, local_parquet)
    df = pd.read_parquet(local_parquet)
    df["mes"] = pd.to_datetime(df["fecha"], errors="coerce").dt.month

    assert "hemoglobina" not in FEATURES and "hbc_corregida" not in FEATURES, \
        "Este modelo NO puede usar hemoglobina: es de lo que se deriva el target."

    missing = [c for c in FEATURES + [TARGET] if c not in df.columns]
    if missing:
        raise ValueError(f"Columnas faltantes en parquet: {missing}")

    data = df[FEATURES + [TARGET]].dropna(subset=[TARGET]).copy()
    for col in NUMERIC_FEATURES:
        data[col] = pd.to_numeric(data[col], errors="coerce")
    for col in CAT_FEATURES:
        data[col] = data[col].fillna("DESCONOCIDO").astype(str)

    X, y = data[FEATURES], data[TARGET].astype(bool)

    # Se parte en train / validación (para elegir el umbral) / test (para reportar).
    # Elegir el umbral en el mismo test con el que se reporta sería hacer trampa.
    X_tr, X_tmp, y_tr, y_tmp = train_test_split(X, y, test_size=0.4, random_state=42, stratify=y)
    X_val, X_test, y_val, y_test = train_test_split(X_tmp, y_tmp, test_size=0.5,
                                                    random_state=42, stratify=y_tmp)

    pipeline = _build_pipeline()
    pipeline.set_params(
        estimator__model__max_iter=args.max_iter,
        estimator__model__learning_rate=args.learning_rate,
        estimator__model__max_leaf_nodes=args.max_leaf_nodes,
        estimator__model__min_samples_leaf=args.min_samples_leaf,
    )
    pipeline.fit(X_tr, y_tr)

    # 1) Umbral elegido en VALIDACIÓN
    p_val = pipeline.predict_proba(X_val)[:, 1]
    umbral, prec_val, rec_val = _umbral_para_recall(y_val, p_val, RECALL_OBJETIVO)
    jlog("Umbral de decisión elegido en validación",
         recall_objetivo=RECALL_OBJETIVO, umbral=round(umbral, 4),
         precision_en_ese_punto=round(prec_val, 4), recall_alcanzado=round(rec_val, 4))

    # 2) Reporte honesto en TEST, con ese umbral
    p_test = pipeline.predict_proba(X_test)[:, 1]
    y_pred = p_test >= umbral

    roc_auc = roc_auc_score(y_test, p_test)
    pr_auc = average_precision_score(y_test, p_test)
    rep = classification_report(y_test, y_pred, output_dict=True, zero_division=0)
    lift = _lift_por_decil(y_test, p_test)

    # Comparación explícita con el umbral 0.5 de antes, para dejar ver la mejora.
    rep_05 = classification_report(y_test, p_test >= 0.5, output_dict=True, zero_division=0)

    jlog("Métricas finales (test)",
         roc_auc=round(roc_auc, 4), pr_auc=round(pr_auc, 4),
         recall_umbral_tuneado=round(rep["True"]["recall"], 4),
         precision_umbral_tuneado=round(rep["True"]["precision"], 4),
         recall_con_umbral_0_5=round(rep_05.get("True", {}).get("recall", 0.0), 4),
         **{k: v for k, v in lift.items() if k.startswith("lift")})

    # El artefacto conserva la decisión de su propia corrida aunque cambie latest_metrics.
    pipeline.umbral_decision_ = umbral
    local_model = "/tmp/modelo.pkl"
    joblib.dump(pipeline, local_model)
    model_s3_key = f"{MODEL_PREFIX}/modelo.pkl"
    s3.upload_file(local_model, S3_BUCKET, model_s3_key)
    version = version_tag()
    s3.upload_file(local_model, S3_BUCKET, f"{MODEL_PREFIX}/{version}/modelo.pkl")
    jlog(f"Modelo subido ({os.path.getsize(local_model) / 1024:.0f} KB)",
         key=f"s3://{S3_BUCKET}/{model_s3_key}")

    metrics = {
        "modelo": "anemia_risk", "features": FEATURES,
        "tipo": "riesgo_tamizaje_sin_hemoglobina",
        "filas_train": len(X_tr), "filas_val": len(X_val), "filas_test": len(X_test),
        "roc_auc": roc_auc,
        "pr_auc": pr_auc,
        # Lo consume infer_anemia.py: la decisión NO se toma en 0.5.
        "umbral_decision": umbral,
        "recall_objetivo": RECALL_OBJETIVO,
        "recall": rep["True"]["recall"],
        "precision": rep["True"]["precision"],
        "f1_macro": f1_score(y_test, y_pred, average="macro"),
        "accuracy": accuracy_score(y_test, y_pred),
        "recall_con_umbral_0_5": rep_05.get("True", {}).get("recall", 0.0),
        "classification_report": rep,
        **lift,
        "job_name": os.environ.get("AWS_BATCH_JOB_ID", "local"),
        "model_key": f"s3://{S3_BUCKET}/{model_s3_key}",
    }
    local_metrics = "/tmp/metrics.json"
    with open(local_metrics, "w") as f:
        json.dump(metrics, f)
    s3.upload_file(local_metrics, S3_BUCKET, f"{MODEL_PREFIX}/latest_metrics.json")
    s3.upload_file(local_metrics, S3_BUCKET, f"{MODEL_PREFIX}/{version}/metrics.json")
    jlog("Entrenamiento de riesgo de tamizaje completado")

    del df, data, X, y, X_tr, X_val, X_test, pipeline
    gc.collect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--max_iter", type=int, default=300)
    parser.add_argument("--learning_rate", type=float, default=0.08)
    parser.add_argument("--max_leaf_nodes", type=int, default=31)
    parser.add_argument("--min_samples_leaf", type=int, default=40)
    args, _ = parser.parse_known_args()
    main(args)
