#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
load_ml_results.py  —  CAPA GOLD (carga de predicciones ML a Redshift)
============================================================================
Carga en las 3 tablas normalizadas las predicciones batch de los modelos
scikit-learn (entrenados e inferidos dentro del contenedor de Airflow):

  pred_anemia       Clasificación  CSV -> prediccion, probabilidad
  pred_cobertura    Regresión      CSV -> meses_cobertura_pred, dias, indicador
  pred_anomalias    IsolationForest CSV -> anomaly_score, es_anomalia

Los scripts de inferencia (src/ml/infer_*.py) ahora incluyen departamento
y establecimiento directamente desde Silver, eliminando la necesidad de
LEFT JOIN con dim_establecimiento.

Idempotente: DELETE por version antes de INSERT.

EJECUTAR:
    python src/03_gold/load_ml_results.py
============================================================================
"""
import io
import os

import boto3
import numpy as np
import pandas as pd
import psycopg2
from psycopg2.extras import execute_values
from psycopg2.extensions import register_adapter, AsIs

from gold_common import get_db_config, jlog

register_adapter(np.int64, lambda v: AsIs(int(v)))
register_adapter(np.float64, lambda v: AsIs(float(v)))
register_adapter(np.bool_, lambda v: AsIs(bool(v)))

BUCKET = os.environ["S3_BUCKET"]
S3 = boto3.client("s3", region_name=os.getenv("AWS_DEFAULT_REGION", "us-east-1"))
DB = get_db_config()

UMBRAL_MESES = float(os.getenv("DIGEMID_UMBRAL_MESES", "2"))
ANOMALY_THRESHOLD = float(os.getenv("ANOMALY_SCORE_THRESHOLD", "0.1"))


def log(m, **kw):
    jlog(m, source="GOLD-ML", **kw)


def _read_csv(prefix, subpath):
    """Lee un CSV de S3."""
    key = f"{prefix}{subpath}"
    try:
        body = S3.get_object(Bucket=BUCKET, Key=key)["Body"].read()
        return pd.read_csv(io.BytesIO(body))
    except Exception as exc:
        log(f"No se pudo leer {key}: {exc}", level="WARNING")
        return pd.DataFrame()


def _f(v):
    return None if v is None or pd.isna(v) else float(v)


def _s(v):
    return None if v is None or pd.isna(v) else str(v)


def _b(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return False
    return bool(v)


def _bn(v):
    """Como _b() pero preserva NULL en vez de forzar False — para columnas
    opcionales (p.ej. riesgo_tamizaje_pred) que pueden no estar presentes
    en CSVs generados antes de entrenar el modelo complementario."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    return bool(v)


def _load_anemia(cur, version):
    """Carga predicciones de anemia en pred_anemia."""
    prefix = "gold/ml/predictions/anemia/"
    preds = _read_csv(prefix, "output/predictions.csv")
    if preds.empty:
        log("Sin predicciones de anemia — omitiendo")
        return 0

    rows = [
        (version,
         _s(r.get("codigo_renipress")),
         _s(r.get("departamento")),
         _s(r.get("establecimiento")),
         _s(r.get("periodo")),
         _s(r.get("prediccion")),
         _f(r.get("probabilidad")),
         _f(r.get("riesgo_tamizaje_prob")),
         _bn(r.get("riesgo_tamizaje_pred")))
        for _, r in preds.iterrows()
    ]

    cur.execute("DELETE FROM pred_anemia WHERE version = %s", (version,))
    execute_values(cur,
        "INSERT INTO pred_anemia "
        "(version, codigo_renipress, departamento, establecimiento, "
        " periodo, prediccion, probabilidad, riesgo_tamizaje_prob, "
        " riesgo_tamizaje_pred) VALUES %s",
        rows, page_size=5000)
    log(f"pred_anemia: {len(rows):,} predicciones cargadas (version {version})")
    return len(rows)


def _asegurar_columnas_medicamento(cur, conn=None):
    """Migración idempotente: añade el medicamento a pred_cobertura si falta.

    El grano real de la tabla siempre fue EESS x MEDICAMENTO, pero solo se
    guardaba el establecimiento: ~8 filas por EESS indistinguibles entre sí. La
    app mostraba 8 tarjetas del mismo sitio sin decir qué medicamento se estaba
    agotando en cada una — una alerta sobre la que no se puede actuar.

    Se aplica aquí (y no como un .sql suelto) para que el DAG de inferencia
    migre solo: los sql/ddl/*.sql de este repo se corren a mano, y depender de
    que alguien se acuerde es como no tener la migración. Equivale a
    sql/ddl/05_pred_cobertura_medicamento.sql.
    """
    columnas = {"codigo_med": "VARCHAR(30)",
                "nombre_med": "VARCHAR(200)",
                "categoria_med": "VARCHAR(40)",
                # Probabilidad de desabastecimiento el mes que viene (0-1). Es la
                # salida real del modelo; meses_cobertura_pred pasó a ser contexto.
                "riesgo_pred": "NUMERIC(6,4)"}
    cur.execute("""SELECT column_name FROM information_schema.columns
                   WHERE table_name = 'pred_cobertura'""")
    existentes = {r[0] for r in cur.fetchall()}
    for col, tipo in columnas.items():
        if col in existentes:
            continue
        # Redshift no soporta ADD COLUMN IF NOT EXISTS.
        cur.execute(f"ALTER TABLE pred_cobertura ADD COLUMN {col} {tipo};")
        if conn is not None:
            conn.commit()
        log(f"pred_cobertura: columna '{col}' añadida (migración 05)")


def _load_cobertura(cur, version):
    """Carga predicciones de cobertura DIGEMID en pred_cobertura."""
    prefix = "gold/ml/predictions/digemid/"
    preds = _read_csv(prefix, "output/predictions.csv")
    if preds.empty:
        log("Sin predicciones de DIGEMID — omitiendo")
        return 0

    rows = [
        (version,
         _s(r.get("codigo_renipress")),
         _s(r.get("departamento")),
         _s(r.get("establecimiento")),
         # El medicamento: sin el, la alerta no dice QUE reponer (ver 05_*.sql)
         _s(r.get("codigo_med")),
         _s(r.get("nombre_med")),
         _s(r.get("categoria_med")),
         _s(r.get("periodo")),
         _f(r.get("meses_cobertura_pred")),
         _f(r.get("dias_cobertura_pred")),
         _f(r.get("riesgo_pred")),
         _s(r.get("indicador_pred")))
        for _, r in preds.iterrows()
    ]

    cur.execute("DELETE FROM pred_cobertura WHERE version = %s", (version,))
    execute_values(cur,
        "INSERT INTO pred_cobertura "
        "(version, codigo_renipress, departamento, establecimiento, "
        " codigo_med, nombre_med, categoria_med, "
        " periodo, meses_cobertura_pred, dias_cobertura_pred, riesgo_pred, indicador_pred) VALUES %s",
        rows, page_size=5000)
    log(f"pred_cobertura: {len(rows):,} predicciones cargadas (version {version})")
    return len(rows)


def _load_anomalias(cur, version):
    """Carga predicciones de anomalías en pred_anomalias."""
    prefix = "gold/ml/predictions/rcf/"
    preds = _read_csv(prefix, "output/predictions.csv")
    if preds.empty:
        log("Sin predicciones de anomalías — omitiendo")
        return 0

    rows = [
        (version,
         _s(r.get("codigo_renipress")),
         _s(r.get("departamento")),
         _s(r.get("establecimiento")),
         _s(r.get("codigo_med")),
         _s(r.get("periodo")),
         _f(r.get("anomaly_score")),
         _b(r.get("es_anomalia")))
        for _, r in preds.iterrows()
    ]

    cur.execute("DELETE FROM pred_anomalias WHERE version = %s", (version,))
    execute_values(cur,
        "INSERT INTO pred_anomalias "
        "(version, codigo_renipress, departamento, establecimiento, "
        " codigo_med, periodo, anomaly_score, es_anomalia) VALUES %s",
        rows, page_size=5000)
    log(f"pred_anomalias: {len(rows):,} predicciones cargadas (version {version})")
    return len(rows)


def _purgar_versiones_antiguas(cur, version):
    """Deja SOLO la versión que se acaba de cargar.

    Cada _load_* hace `DELETE ... WHERE version = %s` antes de insertar, lo que lo
    hace idempotente para SU versión — pero no borra las anteriores. Y como ningún
    consumidor (dashboard, Lambda, Power BI) filtra por `version`, cada corrida de
    inferencia DUPLICABA todo: con 2 versiones cargadas, pred_anemia mostraba
    421.908 predicciones cuando solo había 210.954, y el conteo de alertas de la app
    salía al doble. Las tablas son un snapshot del último modelo, no un histórico.
    """
    for tabla in ["pred_anemia", "pred_cobertura", "pred_anomalias"]:
        cur.execute(f"DELETE FROM {tabla} WHERE version <> %s", (version,))
        if cur.rowcount:
            log(f"{tabla}: purgadas {cur.rowcount:,} filas de versiones anteriores")


# ── Fases del loader (ver load_to_rds.py) ─────────────────────────────────────
# Aquí la "dimensión" es la migración de esquema; los "hechos" son las 3 tablas
# de predicciones + la purga de versiones, que en 2PC se confirman juntas.

def extract():
    return {"version": os.getenv("ML_VERSION", pd.Timestamp.utcnow().strftime("%Y%m%d"))}


def stage_dimensions(cur, data):
    _asegurar_columnas_medicamento(cur)


def stage_facts(cur, data):
    version = data["version"]
    total = _load_anemia(cur, version)
    total += _load_cobertura(cur, version)
    total += _load_anomalias(cur, version)
    _purgar_versiones_antiguas(cur, version)
    return total


def summarize(cur):
    for tabla in ["pred_anemia", "pred_cobertura", "pred_anomalias"]:
        cur.execute(f"SELECT count(*) FROM {tabla}")
        log(f"Total en {tabla}: {cur.fetchone()[0]:,} filas")


def main():
    conn = psycopg2.connect(**DB)
    conn.autocommit = False
    cur = conn.cursor()
    log(f"Conectado a {DB['dbname']}@{DB['host']}")

    version = extract()["version"]
    total = 0

    total += _load_anemia(cur, version)
    conn.commit()
    _asegurar_columnas_medicamento(cur, conn)
    total += _load_cobertura(cur, version)
    conn.commit()
    total += _load_anomalias(cur, version)
    conn.commit()

    _purgar_versiones_antiguas(cur, version)
    conn.commit()

    # Resumen final
    for tabla in ["pred_anemia", "pred_cobertura", "pred_anomalias"]:
        cur.execute(f"SELECT count(*) FROM {tabla}")
        count = cur.fetchone()[0]
        log(f"Total en {tabla}: {count:,} filas")

    cur.close()
    conn.close()
    log(f"Carga de predicciones ML completada. Total: {total:,} filas.")


if __name__ == "__main__":
    main()
