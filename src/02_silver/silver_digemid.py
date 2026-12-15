#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
silver_digemid.py  —  CAPA SILVER (DIGEMID / disponibilidad de medicamentos)
============================================================================
Lee la hoja RESUMEN de los Excel de DIGEMID desde Bronze S3 (disponibilidad de
medicamentos por establecimiento y mes), la limpia y escribe un Parquet en Silver.

    Bronze:  s3://<bucket>/bronze/digemid/<anio>/<mes>/<REGION>_<YYYYMM>.xlsx
    Silver:  s3://<bucket>/silver/digemid/disponibilidad_eess.parquet

Por defecto procesa el ÚLTIMO mes disponible de cada región (rápido: ~8 archivos).
Para procesar meses específicos:
    DIGEMID_PERIODOS=202602,202603,202604   (lista de YYYYMM)

EJECUTAR:
    docker compose run --rm airflow-scheduler python /opt/airflow/src/02_silver/silver_digemid.py
============================================================================
"""
import os
import sys

import openpyxl
import pandas as pd

# ── Plomería Batch/Fargate (sin lógica de negocio): args(env) + cliente S3 por IAM Role/env + Quality Gate GE ──
from silver_common import resolve_args, make_s3_client, run_quality_gate, completed_digemid_keys
ARGS = resolve_args()
BUCKET = ARGS["S3_BUCKET"]
S3 = make_s3_client(ARGS)
SILVER_KEY = "silver/digemid/disponibilidad_eess.parquet"

# Columnas de interés en la hoja RESUMEN
COLS = ["CODDISA", "NOMDISA", "CODIGO_PRE", "ESTABLEC", "SOBRESTOCK", "NORMOSTOCK",
        "SUBSTOCK", "DESABASTECIDO", "TOTAL", "DESABASTECIDOX", "SUBSTOCKX", "DISPO"]


def log(m):
    print(f"[SILVER-DIGEMID] {m}", flush=True)


def num(v):
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def parse_key(key):
    """De 'bronze/digemid/2026/04/MOQUEGUA_202604.xlsx' -> (region, periodo)."""
    base = os.path.basename(key)[:-5]      # sin .xlsx
    parts = base.split("_")
    periodo = parts[-1]                     # YYYYMM
    region = "_".join(parts[:-1])
    return region, periodo


def select_files():
    paginator = S3.get_paginator("list_objects_v2")
    keys = []
    for page in paginator.paginate(Bucket=BUCKET, Prefix="bronze/digemid/"):
        for o in page.get("Contents", []):
            if o["Key"].lower().endswith(".xlsx"):
                keys.append(o["Key"])
    keys = completed_digemid_keys(S3, BUCKET, keys)
    if not keys:
        log("ERROR: no se encontraron .xlsx en bronze/digemid/")
        sys.exit(1)

    periodos_env = os.getenv("DIGEMID_PERIODOS", "").strip()
    if periodos_env.lower() in ("all", "*", "todos"):
        return keys
    if periodos_env:
        wanted = {p.strip() for p in periodos_env.split(",")}
        sel = [k for k in keys if parse_key(k)[1] in wanted]
        log(f"Filtrando por periodos {sorted(wanted)}: {len(sel)} archivos")
        return sel

    # Por defecto: último periodo de cada región
    latest = {}
    for k in keys:
        region, periodo = parse_key(k)
        if region not in latest or periodo > latest[region][0]:
            latest[region] = (periodo, k)
    sel = [v[1] for v in latest.values()]
    log(f"Último mes por región: {len(sel)} archivos")
    return sel


def read_resumen(local, periodo):
    wb = openpyxl.load_workbook(local, read_only=True, data_only=True)
    sheet = "RESUMEN" if "RESUMEN" in wb.sheetnames else wb.sheetnames[0]
    ws = wb[sheet]
    header, idx, rows = None, {}, []
    for r in ws.iter_rows(values_only=True):
        if header is None:
            if r and str(r[0]).strip().upper() == "CODDISA":
                header = [str(c).strip().upper() if c is not None else "" for c in r]
                idx = {c: header.index(c) for c in COLS if c in header}
            continue
        if r is None or all(c is None for c in r):
            continue
        rows.append(r)
    wb.close()

    out = []
    for r in rows:
        def g(col, r=r):  # r ligado: la funcion se usa dentro de esta misma iteracion
            i = idx.get(col)
            return r[i] if i is not None and i < len(r) else None
        cod = str(g("CODIGO_PRE") or "").strip()
        if not cod:
            continue
        out.append({
            "coddisa": str(g("CODDISA") or "").strip(),
            "nomdisa": str(g("NOMDISA") or "").strip(),
            "codigo_renipress": cod,
            "establecimiento": str(g("ESTABLEC") or "").strip(),
            "periodo": periodo,
            "anio": int(periodo[:4]),
            "mes": int(periodo[4:6]),
            "sobrestock": num(g("SOBRESTOCK")),
            "normostock": num(g("NORMOSTOCK")),
            "substock": num(g("SUBSTOCK")),
            "desabastecido": num(g("DESABASTECIDO")),
            "total_productos": num(g("TOTAL")),
            "pct_desabastecido": num(g("DESABASTECIDOX")),
            "pct_substock": num(g("SUBSTOCKX")),
            "pct_disponibilidad": num(g("DISPO")),
        })
    return out


def main():
    files = select_files()
    records = []
    for key in files:
        region, periodo = parse_key(key)
        local = "/tmp/digemid.xlsx"
        S3.download_file(BUCKET, key, local)
        recs = read_resumen(local, periodo)
        records.extend(recs)
        log(f"OK {os.path.basename(key)}: {len(recs)} establecimientos")

    if not records:
        log("ERROR: no se extrajo ningún registro.")
        sys.exit(1)

    df = pd.DataFrame(records)
    df = df[df["total_productos"].fillna(0) > 0]
    log(f"TOTAL Silver DIGEMID: {len(df):,} filas "
        f"({df['nomdisa'].nunique()} regiones, {df['periodo'].nunique()} periodos)")

    # ── Quality Gate (Great Expectations) — aborta el job si no se supera el umbral ──
    run_quality_gate("disponibilidad_eess", df)
    local = "/tmp/disponibilidad_eess.parquet"
    df.to_parquet(local, index=False)
    S3.upload_file(local, BUCKET, SILVER_KEY)
    log(f"Parquet escrito en s3://{BUCKET}/{SILVER_KEY}")
    log("Capa Silver (DIGEMID) completada con éxito.")


if __name__ == "__main__":
    main()