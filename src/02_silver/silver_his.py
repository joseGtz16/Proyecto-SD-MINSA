#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
silver_his.py  —  CAPA SILVER (SIEN-HIS / anemia)   [v3: filtro de regiones críticas]
============================================================================
Lee los CSV de hemoglobina (Hb/) del SIEN desde Bronze S3, los limpia y
escribe un Parquet limpio en Silver.

NUEVO (v3): se enfoca SOLO en las regiones críticas de anemia (indicación del
profesor). Por defecto: Puno, Loreto, Apurímac, Moquegua.
Para cambiarlas:  SIEN_DEPARTAMENTOS=PUNO,LORETO,APURIMAC,MOQUEGUA

REGLAS DE CALIDAD:
  * Imputación de indicadores sí/no (vacío -> 0).
  * Hemoglobina/hbc: NO se imputan; se exige que estén presentes.
  * Textos sin dato -> 'SIN DATO'. Claves faltantes -> se descarta la fila

EJECUTAR:
    docker compose run --rm airflow-scheduler python /opt/airflow/src/02_silver/silver_his.py
============================================================================
"""
import io
import os
import sys
import unicodedata

import pandas as pd

# ── Plomería Batch/Fargate (sin lógica de negocio): args(env) + cliente S3 por IAM Role/env + Quality Gate GE ──
from silver_common import resolve_args, make_s3_client, run_quality_gate
ARGS = resolve_args()
BUCKET = ARGS["S3_BUCKET"]
S3 = make_s3_client(ARGS)
GRUPOS = os.getenv("SIEN_GRUPOS", "menores_5,ninos_5_11").split(",")
ANIOS = os.getenv("SIEN_ANIOS", "2025").split(",")
SILVER_KEY = "silver/sien_his/atenciones_anemia.parquet"


def norm(s):
    """Mayúsculas, sin tildes, sin espacios extra (para comparar regiones)."""
    s = unicodedata.normalize("NFKD", str(s))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.strip().upper()


# Regiones críticas de anemia (indicación del profesor)
DEPS = {norm(d) for d in os.getenv(
    "SIEN_DEPARTAMENTOS", "PUNO,LORETO,APURIMAC,MOQUEGUA").split(",")}

COLS_REQ = {"Sexo", "EdadMeses", "FechaAtencion", "Hemoglobina", "Hbc", "Dx_anemia",
            "Renipress", "EESS", "Diresa", "Red", "Microred",
            "UbigeoREN", "DepartamentoREN", "ProvinciaREN", "DistritoREN", "AlturaREN",
            "Juntos", "SIS", "Qaliwarma", "Cred", "Suplementacion", "Consejeria"}


def log(m):
    print(f"[SILVER] {m}", flush=True)


def flag(v):
    return 1 if str(v).strip() == "1" else 0


def txt(v):
    v = str(v).strip()
    return v if v else "SIN DATO"


def list_keys():
    found = []
    paginator = S3.get_paginator("list_objects_v2")
    for g in GRUPOS:
        for a in ANIOS:
            prefix = f"bronze/sien_his/{g.strip()}/{a.strip()}/Hb/"
            n = 0
            for page in paginator.paginate(Bucket=BUCKET, Prefix=prefix):
                for obj in page.get("Contents", []):
                    if not obj["Key"].lower().endswith(".csv"):
                        continue
                    # Filtro por región en el nombre del archivo (ej. "Niños PUNO.csv")
                    fname = norm(os.path.basename(obj["Key"]))
                    if not any(dep in fname for dep in DEPS):
                        continue
                    found.append((g.strip(), obj["Key"]))
                    n += 1
            log(f"{prefix} -> {n} archivos (regiones críticas)")
    if not found:
        log(f"ERROR: no se encontraron CSV de las regiones {sorted(DEPS)}.")
        sys.exit(1)
    return found


def clean_one(df, grupo):
    o = pd.DataFrame()
    o["sexo"] = df["Sexo"].str.strip().str.upper()
    o["grupo_edad"] = grupo
    o["edad_meses"] = pd.to_numeric(df["EdadMeses"], errors="coerce")
    o["fecha"] = pd.to_datetime(df["FechaAtencion"].str.strip(),
                                format="%m/%d/%Y", errors="coerce")
    o["hemoglobina"] = pd.to_numeric(df["Hemoglobina"], errors="coerce")
    o["hbc_corregida"] = pd.to_numeric(df["Hbc"], errors="coerce")
    o["dx_anemia"] = df["Dx_anemia"].str.strip()
    o["es_anemia"] = (o["dx_anemia"] != "Normal")
    cn = df["EESS"].apply(lambda e: [p.strip() for p in str(e).split(" - ")])
    o["categoria"] = cn.apply(lambda p: txt(p[0] if p else ""))
    o["nombre_eess"] = cn.apply(lambda p: txt(p[-1] if p else ""))
    o["codigo_renipress"] = df["Renipress"].str.strip()
    o["diresa"] = df["Diresa"].apply(txt)
    o["red"] = df["Red"].apply(txt)
    o["microred"] = df["Microred"].apply(txt)
    o["ubigeo"] = df["UbigeoREN"].str.strip()
    o["departamento"] = df["DepartamentoREN"].apply(txt)
    o["provincia"] = df["ProvinciaREN"].apply(txt)
    o["distrito"] = df["DistritoREN"].apply(txt)
    o["altitud_msnm"] = pd.to_numeric(df["AlturaREN"], errors="coerce")
    o["tiene_juntos"] = df["Juntos"].apply(flag)
    o["tiene_sis"] = df["SIS"].apply(flag)
    o["tiene_qaliwarma"] = df["Qaliwarma"].apply(flag)
    o["tuvo_cred"] = df["Cred"].apply(flag)
    o["recibio_hierro"] = df["Suplementacion"].apply(flag)
    o["recibio_consejeria"] = df["Consejeria"].apply(flag)

    o = o[o["sexo"].isin(["M", "F"])]
    o = o[o["fecha"].notna()]
    o = o[o["codigo_renipress"].str.len() > 0]
    o = o[o["ubigeo"].str.len() > 0]
    o = o[o["dx_anemia"].str.len() > 0]
    o = o[o["hemoglobina"].notna()]
    o = o[o["hbc_corregida"].notna()]
    o = o[o["edad_meses"].notna()]
    # Seguridad: solo regiones críticas (por si un archivo trae mezcla)
    o = o[o["departamento"].apply(lambda d: norm(d) in DEPS)]
    return o


def main():
    log(f"Regiones críticas de anemia: {sorted(DEPS)}")
    keys = list_keys()
    frames = []
    for grupo, key in keys:
        obj = S3.get_object(Bucket=BUCKET, Key=key)
        df = pd.read_csv(io.BytesIO(obj["Body"].read()),
                         dtype=str, keep_default_na=False, encoding="utf-8-sig")
        df.columns = [c.strip() for c in df.columns]
        if not COLS_REQ.issubset(set(df.columns)):
            log(f"OMITIDO (columnas no coinciden): {key}")
            continue
        clean = clean_one(df, grupo)
        frames.append(clean)
        log(f"OK {os.path.basename(key)} [{grupo}]: {len(clean)} filas limpias")

    if not frames:
        log("ERROR: ningún archivo válido.")
        sys.exit(1)

    silver = pd.concat(frames, ignore_index=True)
    nn = int(silver.drop(columns=["altitud_msnm"]).isna().sum().sum())
    log(f"TOTAL Silver: {len(silver):,} atenciones limpias "
        f"({silver['departamento'].nunique()} departamentos: "
        f"{sorted(silver['departamento'].unique())})")
    log(f"Vacíos en campos clave/medidas/indicadores: {nn} (debe ser 0)")

    # ── Quality Gate (Great Expectations) — aborta el job si no se supera el umbral ──
    run_quality_gate("atenciones_anemia", silver)
    local = "/tmp/atenciones_anemia.parquet"
    silver.to_parquet(local, index=False)
    S3.upload_file(local, BUCKET, SILVER_KEY)
    log(f"Parquet escrito en s3://{BUCKET}/{SILVER_KEY}")
    log("Capa Silver (SIEN-HIS) completada con éxito.")


if __name__ == "__main__":
    main()