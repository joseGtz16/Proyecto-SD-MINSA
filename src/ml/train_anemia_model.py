#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
train_anemia_model.py — Modelo 1: severidad de anemia SIN fuga de datos.

QUÉ CAMBIÓ Y POR QUÉ
────────────────────
La versión anterior entrenaba así:

    features = [edad_meses, hemoglobina, altitud_msnm, categoria, distrito]
    target   = dx_anemia

y reportaba accuracy = 0.9941. Ese número era un espejismo: `dx_anemia` se
CALCULA a partir de `Hbc` (hemoglobina corregida por altitud) aplicando los
puntos de corte de la OMS — ver silver_his.py. Es decir, se le entregaban al
modelo los dos ingredientes exactos de la fórmula clínica y se le pedía adivinar
el resultado de esa fórmula. No medía capacidad predictiva: medía que un
RandomForest puede memorizar una regla determinista.

Y aun con la fuga, fallaba justo donde importa: recall de "Anemia Severa" = 0.52.
Un modelo con 99.4% de exactitud que perdía a 1 de cada 2 niños graves.

Ahora `hemoglobina` y `hbc_corregida` están PROHIBIDAS como features. El modelo
predice la severidad a partir de lo que se sabe ANTES de pinchar al niño
(demografía, altitud, programas sociales), que es la pregunta con valor de
negocio: ¿a quién priorizamos para tamizaje y suplementación?

Esto BAJA las métricas de portada — y es correcto que las baje. Un accuracy más
bajo pero real vale infinitamente más que un 99% que solo describe una división.
Por eso se compara siempre contra un DummyClassifier: la cifra defendible no es
el accuracy absoluto, es cuánto le ganamos al azar.

AUDITORÍA DE FUGA CONCURRENTE: `recibio_hierro` y `recibio_consejeria` se
registran en la MISMA atención, así que podrían ser consecuencia del diagnóstico
y no un predictor previo. Con --ablacion se entrena también sin ellas y se
reportan ambos resultados, para poder decidir con evidencia.

  Features: edad_meses, altitud_msnm, mes, sexo, categoria, distrito,
            programas sociales (juntos/SIS/Qaliwarma/CRED/hierro/consejería)
  Target:   dx_anemia (Normal / Anemia Leve / Moderada / Severa)
"""
from __future__ import annotations

import argparse
import gc
import json
import os

import boto3
import joblib
import pandas as pd
from _ml_common import version_tag
from sklearn.compose import ColumnTransformer
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import (accuracy_score, balanced_accuracy_score,
                             classification_report, f1_score)
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import TargetEncoder

S3_BUCKET = os.environ.get("S3_BUCKET")
AWS_REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")
SILVER_KEY = "silver/sien_his/atenciones_anemia.parquet"
MODEL_PREFIX = "models/anemia"

# PROHIBIDO añadir aquí `hemoglobina` o `hbc_corregida`: dx_anemia se deriva de
# ellas por fórmula OMS y el modelo dejaría de predecir para pasar a copiar.
FUGA = {"hemoglobina", "hbc_corregida", "es_anemia", "dx_anemia"}

# Tratamiento recibido EN la misma atención: puede ser consecuencia del
# diagnóstico, no causa. Se aísla para poder medir su efecto (ver --ablacion).
FEATURES_CONCURRENTES = ["recibio_hierro", "recibio_consejeria"]

NUMERIC_BASE = ["edad_meses", "altitud_msnm", "mes",
                "tiene_juntos", "tiene_sis", "tiene_qaliwarma", "tuvo_cred"]
CAT_FEATURES = ["sexo", "categoria", "distrito", "grupo_edad"]
NUMERIC_FEATURES = NUMERIC_BASE + FEATURES_CONCURRENTES
FEATURES = NUMERIC_FEATURES + CAT_FEATURES
TARGET = "dx_anemia"


def jlog(message, source="ML-ANEMIA", **kw):
    print(json.dumps({"source": source, "message": message, **kw},
                     ensure_ascii=False, default=str), flush=True)


def _build_pipeline(numeric_features: list[str]) -> Pipeline:
    # TargetEncoder en vez de las categorías nativas de HistGradientBoosting:
    # `distrito` tiene 263 valores distintos y el soporte nativo topa en 255.
    # TargetEncoder hace cross-fitting interno, así que no filtra el target.
    pre = ColumnTransformer([
        ("num", "passthrough", numeric_features),
        ("cat", TargetEncoder(smooth="auto", random_state=42), CAT_FEATURES),
    ])
    clf = HistGradientBoostingClassifier(
        # Anemia Severa es ~0.06% de las atenciones. Sin reponderar, el modelo
        # aprende a no predecirla nunca.
        class_weight="balanced",
        random_state=42,
    )
    return Pipeline([("preprocessor", pre), ("model", clf)])


def _evaluar(nombre, pipeline, X_train, y_train, X_test, y_test, args) -> dict:
    pipeline.set_params(
        model__max_iter=args.max_iter,
        model__learning_rate=args.learning_rate,
        model__max_leaf_nodes=args.max_leaf_nodes,
        model__min_samples_leaf=args.min_samples_leaf,
    )
    pipeline.fit(X_train, y_train)
    y_pred = pipeline.predict(X_test)

    rep = classification_report(y_test, y_pred, output_dict=True, zero_division=0)
    out = {
        "accuracy": accuracy_score(y_test, y_pred),
        "balanced_accuracy": balanced_accuracy_score(y_test, y_pred),
        "f1_macro": f1_score(y_test, y_pred, average="macro"),
        "classification_report": rep,
    }
    jlog(f"Evaluación [{nombre}]",
         accuracy=round(out["accuracy"], 4),
         balanced_accuracy=round(out["balanced_accuracy"], 4),
         f1_macro=round(out["f1_macro"], 4),
         recall_severa=round(rep.get("Anemia Severa", {}).get("recall", 0.0), 4))
    return out


def main(args):
    if not S3_BUCKET:
        raise ValueError("La variable de entorno S3_BUCKET no está definida.")

    s3 = boto3.client("s3", region_name=AWS_REGION)
    local_parquet = "/tmp/atenciones_anemia.parquet"
    jlog(f"Descargando {SILVER_KEY} de S3...")
    s3.download_file(S3_BUCKET, SILVER_KEY, local_parquet)
    df = pd.read_parquet(local_parquet)
    df["mes"] = pd.to_datetime(df["fecha"], errors="coerce").dt.month

    filtradas = FUGA & set(FEATURES)
    if filtradas:
        raise AssertionError(f"Features con fuga de datos en el modelo: {filtradas}")

    missing = [c for c in FEATURES + [TARGET] if c not in df.columns]
    if missing:
        raise ValueError(f"Columnas faltantes en parquet: {missing}")

    data = df[FEATURES + [TARGET]].dropna(subset=[TARGET]).copy()
    for col in NUMERIC_FEATURES:
        data[col] = pd.to_numeric(data[col], errors="coerce")
    for col in CAT_FEATURES:
        data[col] = data[col].astype(str).fillna("DESCONOCIDO")

    X, y = data[FEATURES], data[TARGET]
    jlog("Distribución del target (así de raro es lo que importa)",
         **{k: int(v) for k, v in y.value_counts().items()})

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, random_state=42, stratify=y)

    # ── BASELINE: el azar. Sin esto, un accuracy alto no significa nada cuando
    #    el 86% de las atenciones son "Normal".
    dummy = DummyClassifier(strategy="stratified", random_state=42).fit(X_train, y_train)
    y_dummy = dummy.predict(X_test)
    base = {
        "accuracy": accuracy_score(y_test, y_dummy),
        "balanced_accuracy": balanced_accuracy_score(y_test, y_dummy),
        "f1_macro": f1_score(y_test, y_dummy, average="macro"),
    }
    jlog("Baseline (DummyClassifier estratificado)",
         **{k: round(v, 4) for k, v in base.items()})

    pipeline = _build_pipeline(NUMERIC_FEATURES)
    res = _evaluar("completo", pipeline, X_train, y_train, X_test, y_test, args)

    # ── Ablación: ¿el modelo depende del tratamiento recibido en la misma visita?
    ablacion = None
    if args.ablacion:
        num_sin = [c for c in NUMERIC_FEATURES if c not in FEATURES_CONCURRENTES]
        feats_sin = num_sin + CAT_FEATURES
        pipe_sin = _build_pipeline(num_sin)
        ablacion = _evaluar("sin features concurrentes", pipe_sin,
                            X_train[feats_sin], y_train, X_test[feats_sin], y_test, args)
        delta = res["balanced_accuracy"] - ablacion["balanced_accuracy"]
        jlog("Ablación de recibio_hierro/recibio_consejeria",
             delta_balanced_accuracy=round(delta, 4),
             interpretacion=("aportan señal genuina" if abs(delta) < 0.03
                             else "SOSPECHOSO: aportan demasiado, revisar fuga concurrente"))

    local_model = "/tmp/modelo.pkl"
    joblib.dump(pipeline, local_model)
    model_s3_key = f"{MODEL_PREFIX}/modelo.pkl"
    s3.upload_file(local_model, S3_BUCKET, model_s3_key)
    version = version_tag()
    s3.upload_file(local_model, S3_BUCKET, f"{MODEL_PREFIX}/{version}/modelo.pkl")
    jlog(f"Modelo subido ({os.path.getsize(local_model) / 1024:.0f} KB)",
         key=f"s3://{S3_BUCKET}/{model_s3_key}")

    metrics = {
        "modelo": "anemia",
        "tipo": "severidad_sin_fuga",
        "features": FEATURES,
        "features_prohibidas": sorted(FUGA),
        "filas_train": len(X_train), "filas_test": len(X_test),
        **res,
        "baseline_dummy": base,
        "mejora_vs_dummy_balanced_acc": res["balanced_accuracy"] - base["balanced_accuracy"],
        "ablacion_sin_concurrentes": ablacion,
        "job_name": os.environ.get("AWS_BATCH_JOB_ID", "local"),
        "model_key": f"s3://{S3_BUCKET}/{model_s3_key}",
    }
    local_metrics = "/tmp/metrics.json"
    with open(local_metrics, "w") as f:
        json.dump(metrics, f)
    s3.upload_file(local_metrics, S3_BUCKET, f"{MODEL_PREFIX}/latest_metrics.json")
    s3.upload_file(local_metrics, S3_BUCKET, f"{MODEL_PREFIX}/{version}/metrics.json")
    jlog("Entrenamiento de anemia completado (sin fuga)")

    del df, data, X, y, X_train, X_test, y_train, y_test, pipeline
    gc.collect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--max_iter", type=int, default=300)
    parser.add_argument("--learning_rate", type=float, default=0.08)
    parser.add_argument("--max_leaf_nodes", type=int, default=31)
    parser.add_argument("--min_samples_leaf", type=int, default=40)
    parser.add_argument("--ablacion", action="store_true", default=True,
                        help="Entrenar también sin recibio_hierro/consejeria y comparar")
    args, _ = parser.parse_known_args()
    main(args)
