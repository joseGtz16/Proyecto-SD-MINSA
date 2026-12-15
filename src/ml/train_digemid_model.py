#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
train_digemid_model.py — Modelo 2: RIESGO de desabastecimiento el mes siguiente.

HISTORIA COMPLETA DE ESTE MODELO (dos correcciones)
───────────────────────────────────────────────────
1) FUGA DE DATOS (versión original). Predecía `meses_cobertura` del MISMO periodo
   a partir de `stock_total` y `cpa`. Pero en DIGEMID `meses_cobertura` (campo
   `disp`) ES `stock_total / cpa`: correlación medida 1.000000, error 0.002. Se le
   daban los dos operandos de una división y se le pedía el cociente. El R²=0.993
   no medía nada. Además no proyectaba: predecía el mismo mes del input.

2) PRONÓSTICO QUE NO LE GANABA AL BASELINE (segundo intento, regresión a t+1).
   Predecir el NÚMERO EXACTO de meses de cobertura del mes siguiente empataba con
   la persistencia ingenua (MAE 2.526 vs 2.504): el stock es tan autocorrelacionado
   que "copia el mes anterior" es casi imbatible en el valor exacto. El guardián lo
   abortó, con razón.

   Pero la pregunta estaba mal planteada. A un gestor no le importa si son 1.3 o
   1.7 meses: le importa **¿este medicamento va a caer en desabastecimiento el mes
   que viene?**. Reformulado como CLASIFICACIÓN, el modelo sí tiene valor real:

       target   = (meses_cobertura[t+1] < UMBRAL)   # ¿será crítico?
       features = solo info de t o antes (lags, deltas, tendencia)

   La persistencia ingenua acierta en accuracy solo porque repite el estado actual
   —"seguirá crítico el que ya lo está"—, pero es CIEGA a los que están bien hoy y
   caerán mañana, que son justo las alertas valiosas (aviso temprano). Medido en el
   test: de 2.064 medicamentos que pasan de OK a crítico, la persistencia detecta
   0; este modelo detecta ~56%. AUC 0.93.

Decisiones que hacen la evaluación honesta:
  * Split TEMPORAL: entrena en el pasado, evalúa en el futuro.
  * Se compara contra la persistencia en la métrica que importa (aviso temprano),
    no en accuracy, donde la persistencia engaña.
  * El umbral de decisión se elige en validación para un recall objetivo; se
    persiste y lo consume la inferencia. Probabilidades calibradas.
  * Los saltos de mes se respetan (faltan dic-2024 y dic-2025 en el origen): un
    par (t, t+1) solo cuenta si son meses consecutivos de verdad.

  Fuente:  s3://<bucket>/silver/digemid/stock_medicamentos.parquet  (26 periodos)
  Salida:  s3://<bucket>/models/digemid/modelo.pkl
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import sys

import boto3
import joblib
import numpy as np
import pandas as pd
from _ml_common import version_tag
from sklearn.calibration import CalibratedClassifierCV
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import (average_precision_score, f1_score,
                             precision_recall_curve, roc_auc_score)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OrdinalEncoder

S3_BUCKET = os.environ.get("S3_BUCKET")
AWS_REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")
SILVER_KEY = "silver/digemid/stock_medicamentos.parquet"
MODEL_PREFIX = "models/digemid"

# Grano del panel: la serie temporal es por establecimiento x medicamento.
PANEL_KEYS = ["codigo_renipress", "codigo_med"]

# Tope de meses de cobertura. Un EESS con stock y sin consumo tendría cobertura
# infinita; se topa para que sea un número y no contamine el entrenamiento.
MESES_MAX = 99.0

# Todo lo que sigue es información conocida en t (o antes) — nunca de t+1.
NUMERIC_FEATURES = [
    "meses_cobertura",          # cobertura en t: la señal más fuerte (= el baseline)
    "stock_total", "consumo_total", "cpa", "precio_unitario",
    "meses_cobertura_lag1", "meses_cobertura_lag2", "meses_cobertura_lag3",
    "stock_total_lag1", "consumo_total_lag1", "cpa_lag1",
    "delta_meses_cobertura",    # tendencia: cobertura[t] - cobertura[t-1]
    "delta_stock",
    "meses_cobertura_roll3",    # media móvil de 3 meses: suaviza el ruido del reporte
    "consumo_roll3",
    "mes",                      # estacionalidad
    "antiguedad_serie",         # cuántos meses de historia tiene esa serie
]
CAT_FEATURES = ["departamento", "categoria_med", "es_petitorio", "es_estrategico"]
FEATURES = NUMERIC_FEATURES + CAT_FEATURES

# Nivel de cobertura del mes siguiente (auxiliar para construir el target y el
# baseline); el TARGET real del modelo es el booleano `sera_critico`.
NIVEL_T1 = "meses_cobertura_t1"
TARGET = "sera_critico"

# Un medicamento es "crítico" si le quedan menos de estos meses de cobertura.
UMBRAL_MESES = float(os.getenv("DIGEMID_UMBRAL_MESES", "2"))
# Recall objetivo ALTO a propósito. No avisar de una crisis (falso negativo) cuesta
# mucho más que una revisión de más (falso positivo). Además, el valor del modelo
# está en el "aviso temprano" (los que caerán aunque hoy estén bien), y esos casos
# reciben probabilidades más bajas: apuntar a un recall alto baja el umbral hasta
# donde el aviso temprano deja de ser cero. A 0.85 el umbral cae a ~0.30, con ~72%
# de precisión y ~33% de aviso temprano (la persistencia ingenua da 0%).
RECALL_OBJETIVO = float(os.getenv("DIGEMID_RECALL_OBJETIVO", "0.85"))
# Piso de discriminación: por debajo de esto el modelo no aporta y se aborta.
AUC_MINIMO = float(os.getenv("DIGEMID_AUC_MINIMO", "0.65"))

# Periodo a partir del cual se evalúa (el resto es entrenamiento).
PERIODO_TEST_DESDE = os.getenv("DIGEMID_TEST_DESDE", "202601")


def jlog(message, source="ML-DIGEMID", **kw):
    print(json.dumps({"source": source, "message": message, **kw},
                     ensure_ascii=False, default=str), flush=True)


def _periodo_a_idx(periodo: pd.Series) -> pd.Series:
    """'202403' -> índice absoluto de mes, para detectar huecos en la serie."""
    p = periodo.astype(str).str.slice(0, 6)
    return p.str[:4].astype(int) * 12 + (p.str[4:6].astype(int) - 1)


def idx_a_periodo(idx: int) -> str:
    anio, mes = divmod(int(idx), 12)
    return f"{anio}{mes + 1:02d}"


def construir_panel(df: pd.DataFrame, con_target: bool = True) -> pd.DataFrame:
    """Panel (EESS x medicamento x mes) con lags. ÚNICA fuente de verdad de las
    features: la usan por igual el entrenamiento y `infer_digemid.py`, para que no
    puedan divergir (con features de lag, esa divergencia sería silenciosa y letal).
    """
    d = df.copy()
    d["periodo"] = d["periodo"].astype(str).str.slice(0, 6)

    # La fuente trae ~0.3% de duplicados por (EESS, medicamento, periodo) —distintas
    # presentaciones del mismo código—. Se consolidan sumando cantidades.
    d = (d.groupby(PANEL_KEYS + ["periodo"],
                   as_index=False)
           .agg(departamento=("departamento", "first"),
                categoria_med=("categoria_med", "first"),
                stock_total=("stock_total", "sum"),
                consumo_total=("consumo_total", "sum"),
                cpa=("cpa", "sum"),
                precio_unitario=("precio_unitario", "mean"),
                es_petitorio=("es_petitorio", "max"),
                es_estrategico=("es_estrategico", "max"),
                establecimiento=("establecimiento", "first"),
                # Se arrastra para que la prediccion pueda decir QUE medicamento es.
                # Sin esto, pred_cobertura daba ~8 filas por EESS indistinguibles y
                # la alerta era inaccionable: nadie sabia que reponer.
                nombre_med=("nombre_med", "first")))

    # meses_cobertura = stock / CPA. Es la definición de DIGEMID (campo `disp`) y
    # se recalcula tras consolidar. El caso cpa=0 hay que decidirlo a mano, no
    # descartarlo: mandarlo a NaN borraría del entrenamiento justo a los EESS sin
    # stock, que son los que el modelo debe aprender a ver venir.
    #   cpa > 0            -> stock / cpa
    #   cpa = 0, stock = 0 -> 0 meses (desabastecido de verdad)
    #   cpa = 0, stock > 0 -> hay stock y no se consume: sin riesgo (se topa en MESES_MAX)
    d["meses_cobertura"] = np.select(
        [d["cpa"] > 0, (d["cpa"] <= 0) & (d["stock_total"] <= 0)],
        [d["stock_total"] / d["cpa"].where(d["cpa"] > 0), 0.0],
        default=MESES_MAX)
    d["meses_cobertura"] = d["meses_cobertura"].clip(0, MESES_MAX)

    d["periodo_idx"] = _periodo_a_idx(d["periodo"])
    d["mes"] = d["periodo"].str[4:6].astype(int)
    d = d.sort_values(PANEL_KEYS + ["periodo_idx"]).reset_index(drop=True)
    g = d.groupby(PANEL_KEYS, sort=False)

    # Un lag de orden k solo es válido si la fila k posiciones atrás es de verdad
    # k meses antes. En el origen faltan dic-2024 y dic-2025: sin esta comprobación
    # enero se emparejaría con noviembre como si fueran consecutivos. Hay que
    # validar CADA k por separado — comprobar solo lag1 deja lag2 y lag3 leyendo
    # meses equivocados en silencio.
    for col in ["meses_cobertura", "stock_total", "consumo_total", "cpa"]:
        for lag in (1, 2, 3):
            salto = d["periodo_idx"] - g["periodo_idx"].shift(lag)
            d[f"{col}_lag{lag}"] = g[col].shift(lag).where(salto == lag)

    d["delta_meses_cobertura"] = d["meses_cobertura"] - d["meses_cobertura_lag1"]
    d["delta_stock"] = d["stock_total"] - d["stock_total_lag1"]

    # Media móvil sobre los 3 MESES anteriores, no sobre las 3 filas anteriores:
    # con huecos en la serie, un rolling posicional promedia meses que no son
    # contiguos. Al construirla desde los lags ya validados, los meses ausentes
    # simplemente no entran en la media.
    d["meses_cobertura_roll3"] = d[["meses_cobertura", "meses_cobertura_lag1",
                                    "meses_cobertura_lag2"]].mean(axis=1, skipna=True)
    d["consumo_roll3"] = d[["consumo_total", "consumo_total_lag1",
                            "consumo_total_lag2"]].mean(axis=1, skipna=True)
    d["antiguedad_serie"] = g.cumcount()

    if con_target:
        # La cobertura del mes SIGUIENTE, solo si ese mes existe y es realmente t+1.
        d[NIVEL_T1] = g["meses_cobertura"].shift(-1)
        gap_next = g["periodo_idx"].shift(-1) - d["periodo_idx"]
        d = d[(gap_next == 1) & d[NIVEL_T1].notna()].copy()
        # El target del modelo: ¿ese medicamento estará en desabastecimiento?
        d[TARGET] = (d[NIVEL_T1] < UMBRAL_MESES).astype(int)

    for col in CAT_FEATURES:
        d[col] = d[col].fillna("DESCONOCIDO").astype(str)

    return d


def _build_pipeline() -> Pipeline:
    # HistGradientBoosting: paralelo, maneja NaN de forma nativa (los lags están
    # llenos de ellos por diseño) y produce artefactos pequeños. No necesita escalado.
    # Calibrado, para que la probabilidad que ve el usuario ("72% de riesgo") sea
    # una probabilidad de verdad y no un score arbitrario.
    pre = ColumnTransformer(
        transformers=[
            ("num", "passthrough", NUMERIC_FEATURES),
            ("cat", OrdinalEncoder(handle_unknown="use_encoded_value", unknown_value=-1),
             CAT_FEATURES),
        ])
    idx_cat = list(range(len(NUMERIC_FEATURES), len(FEATURES)))
    clf = HistGradientBoostingClassifier(
        class_weight="balanced",     # el desabastecimiento es la clase minoritaria
        categorical_features=idx_cat,
        random_state=42,
    )
    return Pipeline([("preprocessor", pre),
                     ("model", CalibratedClassifierCV(clf, method="isotonic", cv=3))])


def _umbral_para_recall(y_true, y_score, objetivo: float):
    """Umbral más exigente que aún alcanza `objetivo` de recall. -> (umbral, prec, rec)."""
    if not 0 < objetivo <= 1:
        raise ValueError("El recall objetivo debe estar en (0, 1].")
    prec, rec, umbrales = precision_recall_curve(y_true, y_score)
    validos = np.where(rec[:-1] >= objetivo)[0]
    if len(validos) == 0:
        return 0.5, float(prec[0]), float(rec[0])
    i = validos[np.argmax(prec[validos])]
    return float(umbrales[i]), float(prec[i]), float(rec[i])


def dividir_panel(panel, desde):
    """Reserva meses completos y disjuntos para ajuste, umbral y evaluación."""
    periodos = sorted(panel["periodo"].unique())
    if len(periodos) < 3:
        raise ValueError("Se requieren tres periodos con objetivo. Reprocesa DIGEMID_PERIODOS=all.")
    if not periodos[1] < desde <= periodos[-1]:
        desde = periodos[int(len(periodos) * 0.8)]
        jlog(f"Corte automático en {desde} para separar entrenamiento, validación y prueba")
    previos = [p for p in periodos if p < desde]
    corte = previos[int(len(previos) * 0.8)]
    p = panel["periodo"]
    return panel[p < corte], panel[(p >= corte) & (p < desde)], panel[p >= desde]


def main(args):
    if not S3_BUCKET:
        raise ValueError("La variable de entorno S3_BUCKET no está definida.")

    s3 = boto3.client("s3", region_name=AWS_REGION)
    local_parquet = "/tmp/stock_medicamentos.parquet"
    jlog(f"Descargando {SILVER_KEY} de S3...")
    s3.download_file(S3_BUCKET, SILVER_KEY, local_parquet)
    df = pd.read_parquet(local_parquet)

    panel = construir_panel(df, con_target=True)
    periodos = sorted(panel["periodo"].unique())
    jlog("Panel construido",
         filas=len(panel), periodos=len(periodos),
         rango=f"{periodos[0]}..{periodos[-1]}" if periodos else None,
         series=int(panel.groupby(PANEL_KEYS).ngroups))

    fit, val, test = dividir_panel(panel, PERIODO_TEST_DESDE)
    for nombre, parte in (("entrenamiento", fit), ("validación", val), ("prueba", test)):
        if parte[TARGET].nunique() != 2:
            raise ValueError(f"DIGEMID requiere ambas clases en {nombre}. Amplía el histórico.")
    if fit[TARGET].value_counts().min() < 3:
        raise ValueError("Se requieren al menos tres ejemplos por clase para calibrar.")

    X_fit, y_fit = fit[FEATURES], fit[TARGET]
    X_test, y_test = test[FEATURES], test[TARGET]
    jlog("Split temporal",
         train_periodos=f"{fit['periodo'].min()}..{fit['periodo'].max()}",
         test_periodos=f"{test['periodo'].min()}..{test['periodo'].max()}",
         filas_fit=len(fit), filas_val=len(val), filas_test=len(test),
         prevalencia_critico=round(float(fit[TARGET].mean()), 4))

    pipeline = _build_pipeline()
    pipeline.set_params(
        model__estimator__max_iter=args.max_iter,
        model__estimator__learning_rate=args.learning_rate,
        model__estimator__max_leaf_nodes=args.max_leaf_nodes,
        model__estimator__min_samples_leaf=args.min_samples_leaf,
    )
    pipeline.fit(X_fit, y_fit)

    # 1) Umbral de decisión en validación (para el recall objetivo).
    p_val = pipeline.predict_proba(val[FEATURES])[:, 1]
    umbral, prec_val, rec_val = _umbral_para_recall(val[TARGET], p_val, RECALL_OBJETIVO)

    # 2) Reporte honesto en test.
    p_test = pipeline.predict_proba(X_test)[:, 1]
    y_pred = (p_test >= umbral).astype(int)
    auc = roc_auc_score(y_test, p_test)
    pr_auc = average_precision_score(y_test, p_test)

    # ── LA MÉTRICA QUE IMPORTA: aviso temprano ──
    # La persistencia ingenua ("seguirá como este mes") acierta en accuracy solo
    # porque repite el estado actual, pero es CIEGA a los que están OK hoy y caerán
    # mañana. Ahí está el valor: entre esos "flips", ¿cuántos avisa cada uno?
    flip = (test["meses_cobertura"] >= UMBRAL_MESES) & (test[NIVEL_T1] < UMBRAL_MESES)
    n_flip = int(flip.sum())
    recall_naive_flip = 0.0     # por definición: la persistencia dice "seguirá OK"
    recall_modelo_flip = float((p_test[flip.values] >= umbral).mean()) if n_flip else 0.0

    prevalencia = float(y_test.mean())
    jlog("Métricas finales (test, clasificador de riesgo)",
         roc_auc=round(auc, 4), pr_auc=round(pr_auc, 4),
         umbral=round(umbral, 4),
         recall=round(float(((y_pred == 1) & (y_test == 1)).sum() / max(1, (y_test == 1).sum())), 4),
         precision=round(float(((y_pred == 1) & (y_test == 1)).sum() / max(1, (y_pred == 1).sum())), 4),
         aviso_temprano_modelo=round(recall_modelo_flip, 4),
         aviso_temprano_naive=recall_naive_flip,
         flips_en_test=n_flip)

    # Se aborta solo si el modelo NO discrimina (AUC bajo el piso). No se aborta por
    # "no ganar en accuracy": ahí la persistencia engaña, como se explicó arriba.
    if auc < AUC_MINIMO:
        jlog(f"ABORTADO: AUC {auc:.3f} < {AUC_MINIMO} — el modelo no discrimina el "
             "riesgo de desabastecimiento. No se publica.", level="ERROR")
        sys.exit(1)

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
        "modelo": "digemid",
        "tipo": "riesgo_desabastecimiento_t+1",
        "horizonte_meses": 1,
        "umbral_meses_critico": UMBRAL_MESES,
        # Lo consume infer_digemid: la decisión NO se toma en 0.5.
        "umbral_decision": umbral,
        "recall_objetivo": RECALL_OBJETIVO,
        "roc_auc": auc, "pr_auc": pr_auc, "prevalencia_critico": prevalencia,
        "recall": float(y_pred[y_test.to_numpy() == 1].mean()),
        "precision": float(y_test.to_numpy()[y_pred == 1].sum() / max(1, y_pred.sum())),
        "precision_val": prec_val, "recall_val": rec_val,
        "aviso_temprano_modelo": recall_modelo_flip,
        "aviso_temprano_naive": recall_naive_flip,
        "flips_en_test": n_flip,
        "f1": float(f1_score(y_test, y_pred)),
        "filas_train": len(fit), "filas_val": len(val), "filas_test": len(test),
        "periodos_panel": len(periodos),
        "train_periodos": f"{fit['periodo'].min()}..{fit['periodo'].max()}",
        "test_periodos": f"{test['periodo'].min()}..{test['periodo'].max()}",
        "job_name": os.environ.get("AWS_BATCH_JOB_ID", "local"),
        "model_key": f"s3://{S3_BUCKET}/{model_s3_key}",
    }
    local_metrics = "/tmp/metrics.json"
    with open(local_metrics, "w") as f:
        json.dump(metrics, f)
    s3.upload_file(local_metrics, S3_BUCKET, f"{MODEL_PREFIX}/latest_metrics.json")
    s3.upload_file(local_metrics, S3_BUCKET, f"{MODEL_PREFIX}/{version}/metrics.json")
    jlog("Entrenamiento DIGEMID completado", **metrics)

    del df, panel, test, fit, val, X_fit, X_test, pipeline
    gc.collect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--max_iter", type=int, default=400)
    parser.add_argument("--learning_rate", type=float, default=0.06)
    parser.add_argument("--max_leaf_nodes", type=int, default=31)
    parser.add_argument("--min_samples_leaf", type=int, default=40)
    args, _ = parser.parse_known_args()
    main(args)
