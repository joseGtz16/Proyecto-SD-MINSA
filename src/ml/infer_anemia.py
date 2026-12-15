#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
infer_anemia.py — Inferencia del Modelo 1: RIESGO de anemia.

POR QUÉ ESTA INFERENCIA SIRVE EL MODELO DE RIESGO Y NO EL DE SEVERIDAD
─────────────────────────────────────────────────────────────────────
La severidad (`dx_anemia`) no es predecible de forma útil, y hay evidencia dura
de las dos ramas posibles:

  * CON hemoglobina: accuracy 0.994, pero `dx_anemia` se deriva de la hemoglobina
    por fórmula OMS. No es un modelo, es una calculadora. Nada que predecir.
  * SIN hemoglobina (medido tras quitar la fuga): recall de "Anemia Severa" = 0.08.
    Hay 123 casos severos en 210.954 atenciones (0.058%). No hay señal que aprender.

Servir cualquiera de las dos como "predicción" al dashboard sería mentir.

El modelo de RIESGO sí es defendible y sí responde a una decisión real —a quién
tamizar y suplementar primero—: ROC AUC 0.73, recall 80% en el umbral ajustado, y
lift 2.8x en el decil superior (tamizando al 10% de mayor riesgo se encuentran 2.8
veces más niños con anemia que al azar). Eso es lo que se sirve.

`train_anemia_model.py` (severidad) se sigue entrenando y publicando sus métricas:
son la evidencia de por qué NO se usa. Pero no alimenta el dashboard.

Escribe en pred_anemia:
  prediccion   -> "Alto riesgo" | "Riesgo medio" | "Bajo riesgo"
  probabilidad -> P(anemia) CALIBRADA (ahora el "Nivel de Certeza" del dashboard
                  es una probabilidad de verdad, no un score arbitrario)
"""
from __future__ import annotations

import gc
import json

import numpy as np
import pandas as pd

from _ml_common import (BUCKET, download_silver_parquet, get_latest_model_key, jlog,
                        load_model_from_s3, s3)
from train_anemia_model import SILVER_KEY
from train_anemia_risk_model import CAT_FEATURES, FEATURES, NUMERIC_FEATURES

RISK_MODEL_PREFIX = "models/anemia_risk/"
OUT_PREFIX = "gold/ml/predictions/anemia/"


def _umbral_riesgo() -> float:
    """Umbral que el entrenamiento eligió en validación para alcanzar el recall
    objetivo (~80%), guardado en models/anemia_risk/latest_metrics.json.

    NO se usa 0.5. El modelo está calibrado y la prevalencia de anemia es ~14%,
    así que casi ninguna probabilidad supera 0.5: decidir en ese punto detectaba
    apenas el 5.7% de los niños anémicos. Medido, no supuesto.
    """
    try:
        obj = s3().get_object(Bucket=BUCKET, Key=f"{RISK_MODEL_PREFIX}latest_metrics.json")
        umbral = float(json.loads(obj["Body"].read())["umbral_decision"])
        jlog(f"Umbral de riesgo leído del entrenamiento: {umbral:.4f}",
             source="ML-ANEMIA-INFER")
        return umbral
    except Exception as exc:  # noqa: BLE001
        jlog(f"No se pudo leer umbral_decision ({exc}); se usa 0.5 de respaldo",
             source="ML-ANEMIA-INFER", level="WARNING")
        return 0.5


def main() -> dict:
    model_key = get_latest_model_key(BUCKET, RISK_MODEL_PREFIX)
    jlog(f"Inferencia de riesgo de anemia con modelo {model_key}",
         source="ML-ANEMIA-INFER")
    pipeline = load_model_from_s3(BUCKET, model_key)

    if set(pipeline.feature_names_in_) != set(FEATURES):
        raise ValueError("Variables incompatibles. Reentrena anemia_risk antes de inferir.")
    df = download_silver_parquet(SILVER_KEY, "/tmp/anemia_infer.parquet")
    df["mes"] = pd.to_datetime(df["fecha"], errors="coerce").dt.month

    missing = [c for c in FEATURES if c not in df.columns]
    if missing:
        raise ValueError(f"Columnas faltantes en {SILVER_KEY}: {missing}")

    # HistGradientBoosting maneja NaN de forma nativa: no se imputa a mano
    # (hacerlo metería un sesgo que el entrenamiento nunca vio).
    feats = df[FEATURES].copy()
    for col in NUMERIC_FEATURES:
        feats[col] = pd.to_numeric(feats[col], errors="coerce")
    for col in CAT_FEATURES:
        feats[col] = feats[col].fillna("DESCONOCIDO").astype(str)

    prob = pipeline.predict_proba(feats)[:, 1]
    umbral = pipeline.umbral_decision_ if hasattr(pipeline, "umbral_decision_") else _umbral_riesgo()

    # Los niveles se definen por PERCENTIL de riesgo, no por el umbral de decisión.
    # Con el umbral (recall 80%) el 54% de los pacientes caía en "Alto riesgo": eso
    # detecta mucho, pero no PRIORIZA nada — marcar a media población no le dice a
    # nadie por dónde empezar. El decil superior sí: es exactamente el grupo con
    # lift 2.8x, donde se encuentran 2.8 veces más casos que tamizando al azar.
    #   Alto  = decil superior de riesgo (10%)  -> a quién tamizar primero
    #   Medio = siguiente 20%
    #   Bajo  = el 70% restante
    corte_alto = float(np.percentile(prob, 90))
    corte_medio = float(np.percentile(prob, 70))
    prediccion = np.select(
        [prob >= corte_alto, prob >= corte_medio],
        ["Alto riesgo", "Riesgo medio"],
        default="Bajo riesgo")

    resultados = pd.DataFrame({
        "codigo_renipress": df["codigo_renipress"].astype(str),
        "periodo": pd.to_datetime(df["fecha"], errors="coerce").dt.strftime("%Y%m"),
        "departamento": df["departamento"].fillna("DESCONOCIDO").astype(str),
        "establecimiento": df["nombre_eess"].fillna("DESCONOCIDO").astype(str),
        "prediccion": prediccion,
        "probabilidad": prob,
        # Bandera de tamizaje: usa el umbral de decisión del entrenamiento (recall
        # 80%). Es una pregunta distinta de la de los niveles: "¿a este niño hay que
        # tamizarlo?" vs "¿en qué decil de prioridad está?".
        "riesgo_tamizaje_pred": prob >= umbral,
        "riesgo_tamizaje_prob": prob,
    })

    pred_local = "/tmp/anemia_predictions.csv"
    resultados.to_csv(pred_local, index=False)
    s3().upload_file(pred_local, BUCKET, f"{OUT_PREFIX}output/predictions.csv")

    reparto = resultados["prediccion"].value_counts().to_dict()
    jlog(f"Predicciones de riesgo subidas ({len(resultados):,} filas)",
         source="ML-ANEMIA-INFER", umbral_tamizaje=round(umbral, 4),
         corte_alto=round(corte_alto, 4), corte_medio=round(corte_medio, 4),
         a_tamizar=int((prob >= umbral).sum()), **reparto)

    metrics = {"modelo": "anemia", "tipo": "riesgo_anemia",
               "filas": len(resultados), "umbral_tamizaje": umbral,
               "corte_alto": corte_alto, "corte_medio": corte_medio,
               "reparto": reparto, "model_key": model_key}
    metrics_file = "/tmp/metrics.json"
    with open(metrics_file, "w") as f:
        json.dump(metrics, f)
    s3().upload_file(metrics_file, BUCKET, f"{OUT_PREFIX}output/metrics.json")

    del df, feats, prob, prediccion, resultados, pipeline
    gc.collect()
    return metrics


if __name__ == "__main__":
    main()
