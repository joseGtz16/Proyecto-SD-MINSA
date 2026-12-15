#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
infer_digemid.py — Inferencia del Modelo 2: RIESGO de desabastecimiento a t+1.

Reutiliza `construir_panel()` de train_digemid_model — misma función, mismas
features. Con lags, duplicar el feature engineering entre train e inferencia
produce un desajuste silencioso (el modelo recibe columnas que significan otra
cosa) y no lo detecta ningún test.

Qué escribe en pred_cobertura, por serie (EESS x medicamento):
  - riesgo_pred          P(caer en desabastecimiento el mes que viene), calibrada
  - indicador_pred       'critico' si riesgo >= umbral (elegido en el entrenamiento)
  - meses_cobertura_pred la cobertura ACTUAL (último mes observado). No es una
                         proyección del número: el modelo de regresión no le ganaba
                         a "copia el mes anterior", así que se muestra el valor real
                         de hoy como contexto, y el pronóstico es el RIESGO.
  - periodo              el mes pronosticado (t+1)
"""
from __future__ import annotations

import gc
import json
import os

import numpy as np
import pandas as pd

from _ml_common import (BUCKET, download_silver_parquet, get_latest_model_key, jlog,
                        load_model_from_s3, s3)
from train_digemid_model import (FEATURES, PANEL_KEYS, SILVER_KEY, construir_panel,
                                 idx_a_periodo)

MODEL_PREFIX = "models/digemid/"
OUT_PREFIX = "gold/ml/predictions/digemid/"
UMBRAL_MESES = float(os.getenv("DIGEMID_UMBRAL_MESES", "2"))

# Antigüedad máxima de la última observación de una serie para poder proyectarla.
# Con 2, se admite que una región reporte con un mes de retraso.
MAX_ANTIGUEDAD_MESES = int(os.getenv("DIGEMID_MAX_ANTIGUEDAD_MESES", "2"))


def _umbral_riesgo() -> float:
    """Umbral de decisión que el entrenamiento eligió (para el recall objetivo),
    guardado en models/digemid/latest_metrics.json. NO se usa 0.5: los casos de
    aviso temprano reciben probabilidades más bajas, y en 0.5 el modelo casi no
    avisaría de ellos (que son justo su valor sobre la persistencia)."""
    try:
        obj = s3().get_object(Bucket=BUCKET, Key=f"{MODEL_PREFIX}latest_metrics.json")
        umbral = float(json.loads(obj["Body"].read())["umbral_decision"])
        jlog(f"Umbral de riesgo leído del entrenamiento: {umbral:.4f}",
             source="ML-DIGEMID-INFER")
        return umbral
    except Exception as exc:  # noqa: BLE001
        jlog(f"No se pudo leer umbral_decision ({exc}); se usa 0.5 de respaldo",
             source="ML-DIGEMID-INFER", level="WARNING")
        return 0.5


def main() -> dict:
    model_key = get_latest_model_key(BUCKET, MODEL_PREFIX)
    jlog(f"Inferencia de DIGEMID con modelo {model_key}", source="ML-DIGEMID-INFER")
    pipeline = load_model_from_s3(BUCKET, model_key)

    df = download_silver_parquet(SILVER_KEY, "/tmp/digemid_infer.parquet")
    panel = construir_panel(df, con_target=False)

    # Última observación de cada serie: es el punto desde el que se proyecta t+1.
    ultimos = (panel.sort_values("periodo_idx")
                    .groupby(PANEL_KEYS, as_index=False, sort=False)
                    .tail(1)
                    .reset_index(drop=True))

    # Las regiones reportan de forma irregular (202601 solo trae 2 de 10 regiones).
    # Sin este filtro, una serie cuya última observación es 202411 produciría un
    # pronóstico para 202412 —un mes ya pasado— que contaminaría las alertas.
    ultimo_idx = int(panel["periodo_idx"].max())
    frescas = ultimos["periodo_idx"] >= (ultimo_idx - MAX_ANTIGUEDAD_MESES)
    descartadas = int((~frescas).sum())
    if descartadas:
        jlog(f"{descartadas:,} series descartadas por datos rancios "
             f"(>{MAX_ANTIGUEDAD_MESES} meses sin reportar)", source="ML-DIGEMID-INFER")
    ultimos = ultimos[frescas].reset_index(drop=True)
    if ultimos.empty:
        raise ValueError("Ninguna serie tiene datos recientes: no hay nada que pronosticar.")

    riesgo = pipeline.predict_proba(ultimos[FEATURES])[:, 1]
    umbral = pipeline.umbral_decision_ if hasattr(pipeline, "umbral_decision_") else _umbral_riesgo()
    cobertura_actual = ultimos["meses_cobertura"].astype(float).clip(0)

    resultados = pd.DataFrame({
        "codigo_renipress": ultimos["codigo_renipress"].astype(str),
        "departamento": ultimos["departamento"].astype(str).fillna("DESCONOCIDO"),
        "establecimiento": ultimos["establecimiento"].astype(str).fillna("DESCONOCIDO"),
        # QUE medicamento: sin esto la alerta no es accionable (no se sabe que reponer).
        "codigo_med": ultimos["codigo_med"].astype(str),
        "nombre_med": ultimos["nombre_med"].astype(str).fillna("DESCONOCIDO"),
        "categoria_med": ultimos["categoria_med"].astype(str).fillna("Otro"),
        # periodo PRONOSTICADO = el mes siguiente al último dato observado
        "periodo": (ultimos["periodo_idx"] + 1).map(idx_a_periodo),
        # Cobertura ACTUAL (contexto), no una proyección del número.
        "meses_cobertura_pred": cobertura_actual.round(2),
        "dias_cobertura_pred": (cobertura_actual * 30).round(0),
        # El pronóstico real: probabilidad de desabastecimiento el mes que viene.
        "riesgo_pred": riesgo,
        "indicador_pred": np.where(riesgo >= umbral, "critico", "ok"),
    })

    pred_local = "/tmp/digemid_predictions.csv"
    resultados.to_csv(pred_local, index=False)
    s3().upload_file(pred_local, BUCKET, f"{OUT_PREFIX}output/predictions.csv")

    n_criticos = int((resultados["indicador_pred"] == "critico").sum())
    jlog(f"Riesgo de desabastecimiento subido ({len(resultados):,} series)",
         source="ML-DIGEMID-INFER",
         periodo_pronosticado=sorted(resultados["periodo"].unique()),
         en_riesgo=n_criticos, umbral=round(umbral, 4))

    metrics = {"modelo": "digemid", "tipo": "riesgo_desabastecimiento_t+1",
               "filas": len(resultados), "en_riesgo": n_criticos,
               "umbral": umbral, "model_key": model_key}
    metrics_file = "/tmp/metrics.json"
    with open(metrics_file, "w") as f:
        json.dump(metrics, f)
    s3().upload_file(metrics_file, BUCKET, f"{OUT_PREFIX}output/metrics.json")

    del df, panel, ultimos, riesgo, resultados, pipeline
    gc.collect()
    return metrics


if __name__ == "__main__":
    main()
