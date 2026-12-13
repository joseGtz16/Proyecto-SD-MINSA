#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
silver_reni.py  —  CAPA SILVER (RENIPRESS / maestro de establecimientos)
============================================================================
Lee el padrón RENIPRESS (NDJSON) desde el Bronze en S3, lo limpia y conforma,
y escribe un maestro único de establecimientos en la capa Silver.

    Bronze:  s3://<bucket>/bronze/renipress/renipress_<fecha>.ndjson
    Silver:  s3://<bucket>/silver/renipress/establecimientos.parquet

Este maestro luego enriquece dim_establecimiento en la capa Gold
(aporta latitud/longitud, clasificación y estado al modelo estrella).

CÓMO EJECUTAR (raíz del proyecto, Docker levantado):
    docker compose run --rm airflow-scheduler python /opt/airflow/src/02_silver/silver_reni.py
============================================================================
"""
import json
import os
import sys

import pandas as pd

# ── Plomería Batch/Fargate (sin lógica de negocio): args(env) + cliente S3 por IAM Role/env + Quality Gate GE ──
from silver_common import resolve_args, make_s3_client, run_quality_gate
ARGS = resolve_args()
BUCKET = ARGS["S3_BUCKET"]
S3 = make_s3_client(ARGS)

BRONZE_PREFIX = "bronze/renipress/"
SILVER_KEY = "silver/renipress/establecimientos.parquet"


def log(m):
    print(f"[SILVER-RENI] {m}", flush=True)


def coord(v, lo, hi):
    """Devuelve la coordenada si es válida y está dentro del Perú; si no, None."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x == 0 or not (lo <= x <= hi):
        return None
    return x


def s(v):
    return str(v).strip() if v not in (None, "") else None


def main():
    # 1) Localizar los NDJSON de RENIPRESS en Bronze
    paginator = S3.get_paginator("list_objects_v2")
    keys = []
    for page in paginator.paginate(Bucket=BUCKET, Prefix=BRONZE_PREFIX):
        for obj in page.get("Contents", []):
            if obj["Key"].lower().endswith(".ndjson"):
                keys.append(obj["Key"])
    if not keys:
        log(f"ERROR: no se encontraron NDJSON en {BRONZE_PREFIX}")
        sys.exit(1)
    # Cada corte contiene el padrón completo. No mezclar fechas.
    keys = [max(keys)]
    log(f"Corte RENIPRESS seleccionado: {keys[0]}")

    # 2) Leer y limpiar
    rows = []
    for key in keys:
        body = S3.get_object(Bucket=BUCKET, Key=key)["Body"].read().decode("utf-8", "ignore")
        n = 0
        for line in body.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            cod = s(r.get("COD_IPRESS"))
            if not cod:
                continue
            cat = s(r.get("CATEGORIA"))
            rows.append({
                "codigo_renipress": cod,
                "nombre": s(r.get("NOMBRE")),
                "clasificacion": s(r.get("CLASIFICACION")),
                "categoria": cat if cat not in (None, "0") else None,
                "departamento": s(r.get("DEPARTAMENTO")),
                "provincia": s(r.get("PROVINCIA")),
                "distrito": s(r.get("DISTRITO")),
                "ubigeo": s(r.get("UBIGEO")),
                "disa": s(r.get("DISA")),
                "red": s(r.get("RED")),
                "microred": s(r.get("MICRORED")),
                "estado": s(r.get("ESTADO")),
                "latitud": coord(r.get("NORTE"), -19.0, 0.0),
                "longitud": coord(r.get("ESTE"), -82.0, -68.0),
            })
            n += 1
        log(f"OK {os.path.basename(key)}: {n} registros")

    df = pd.DataFrame(rows)
    antes = len(df)
    df = df.drop_duplicates("codigo_renipress", keep="first")
    log(f"Establecimientos únicos: {len(df)} (de {antes} filas)")
    log(f"Con coordenadas válidas: {df['latitud'].notna().sum()}")

    # 3) Escribir a Silver
    # ── Quality Gate (Great Expectations) — aborta el job si no se supera el umbral ──
    run_quality_gate("establecimientos", df)
    local = "/tmp/establecimientos.parquet"
    df.to_parquet(local, index=False)
    S3.upload_file(local, BUCKET, SILVER_KEY)
    log(f"Parquet escrito en s3://{BUCKET}/{SILVER_KEY}")
    log("Capa Silver (RENIPRESS) completada con éxito.")


if __name__ == "__main__":
    main()