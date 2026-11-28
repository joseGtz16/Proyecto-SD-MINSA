#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
silver_dci.py  —  CAPA SILVER (SIEN-HIS / desnutrición crónica - DCI)
============================================================================
Lee los CSV de peso/talla (Pt/) del SIEN desde Bronze S3, los limpia y escribe
un Parquet en Silver. Se enfoca en las 3 regiones críticas de DCI
(Huancavelica, Cajamarca, Amazonas).   

DEFINICIÓN DCI (estándar OMS): desnutrición crónica = z-score talla/edad (ZTE)
menor a -2. Se conserva además la etiqueta Dx_TE como referencia.

REGLAS DE CALIDAD:
  * Imputación de indicadores sí/no (vacío -> 0).
  * Peso, talla y z-score talla/edad: se EXIGEN presentes (no se imputan).
  * Textos sin dato -> 'SIN DATO'. Claves faltantes -> se descarta la fila.

Cambiar regiones:  SIEN_DEPARTAMENTOS_DCI=HUANCAVELICA,CAJAMARCA,AMAZONAS

EJECUTAR:
    docker compose run --rm airflow-scheduler python /opt/airflow/src/02_silver/silver_dci.py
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
SILVER_KEY = "silver/sien_his/evaluaciones_dci.parquet"


def norm(s):
    s = unicodedata.normalize("NFKD", str(s))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.strip().upper()


# Regiones críticas de DCI (indicación del profesor)
DEPS = {norm(d) for d in os.getenv(
    "SIEN_DEPARTAMENTOS_DCI", "HUANCAVELICA,CAJAMARCA,AMAZONAS").split(",")}

COLS_REQ = {"Sexo", "EdadMeses", "FechaAtencion", "Peso", "Talla",
            "PTZ", "ZTE", "ZPE", "Dx_PT", "Dx_TE", "Dx_PE",
            "Renipress", "EESS", "Diresa", "Red", "Microred",
            "UbigeoREN", "DepartamentoREN", "ProvinciaREN", "DistritoREN", "AlturaREN",
            "Juntos", "SIS", "Qaliwarma", "Cred", "Suplementacion", "Consejeria"}


def log(m):
    print(f"[SILVER-DCI] {m}", flush=True)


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
            prefix = f"bronze/sien_his/{g.strip()}/{a.strip()}/Pt/"
            n = 0
            for page in paginator.paginate(Bucket=BUCKET, Prefix=prefix):
                for obj in page.get("Contents", []):
                    if not obj["Key"].lower().endswith(".csv"):
                        continue
                    fname = norm(os.path.basename(obj["Key"]))
                    if not any(dep in fname for dep in DEPS):
                        continue
                    found.append((g.strip(), obj["Key"]))
                    n += 1
            log(f"{prefix} -> {n} archivos (regiones DCI)")
    if not found:
        log(f"ERROR: no se encontraron CSV Pt de las regiones {sorted(DEPS)}.")
        sys.exit(1)
    return found


def clean_one(df, grupo):
    o = pd.DataFrame()
    o["sexo"] = df["Sexo"].str.strip().str.upper()
    o["grupo_edad"] = grupo
    o["edad_meses"] = pd.to_numeric(df["EdadMeses"], errors="coerce")
    o["fecha"] = pd.to_datetime(df["FechaAtencion"].str.strip(),
                                format="%m/%d/%Y", errors="coerce")
    o["peso"] = pd.to_numeric(df["Peso"], errors="coerce")
    o["talla"] = pd.to_numeric(df["Talla"], errors="coerce")
    o["z_peso_talla"] = pd.to_numeric(df["PTZ"], errors="coerce")
    o["z_talla_edad"] = pd.to_numeric(df["ZTE"], errors="coerce")
    o["z_peso_edad"] = pd.to_numeric(df["ZPE"], errors="coerce")
    o["dx_pt"] = df["Dx_PT"].apply(txt)
    o["dx_te"] = df["Dx_TE"].apply(txt)
    o["dx_pe"] = df["Dx_PE"].apply(txt)
    # DCI estándar OMS: talla/edad < -2
    o["es_dci"] = o["z_talla_edad"] < -2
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
    o["recibio_suplemento"] = df["Suplementacion"].apply(flag)
    o["recibio_consejeria"] = df["Consejeria"].apply(flag)

    o = o[o["sexo"].isin(["M", "F"])]
    o = o[o["fecha"].notna()]
    o = o[o["codigo_renipress"].str.len() > 0]
    o = o[o["ubigeo"].str.len() > 0]
    o = o[o["edad_meses"].notna()]
    o = o[o["peso"].notna()]
    o = o[o["talla"].notna()]
    o = o[o["z_talla_edad"].notna()]
    # Seguridad: solo regiones DCI
    o = o[o["departamento"].apply(lambda d: norm(d) in DEPS)]
    return o


def main():
    log(f"Regiones críticas de DCI: {sorted(DEPS)}")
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
    tasa = round(100.0 * silver["es_dci"].sum() / len(silver), 1)
    log(f"TOTAL Silver DCI: {len(silver):,} evaluaciones "
        f"({silver['departamento'].nunique()} departamentos: "
        f"{sorted(silver['departamento'].unique())})")
    log(f"Tasa de desnutrición crónica (ZTE < -2): {tasa}%")

    # ── Quality Gate (Great Expectations) — aborta el job si no se supera el umbral ──
    run_quality_gate("evaluaciones_dci", silver)
    local = "/tmp/evaluaciones_dci.parquet"
    silver.to_parquet(local, index=False)
    S3.upload_file(local, BUCKET, SILVER_KEY)
    log(f"Parquet escrito en s3://{BUCKET}/{SILVER_KEY}")
    log("Capa Silver (DCI) completada con éxito.")


if __name__ == "__main__":
    main()