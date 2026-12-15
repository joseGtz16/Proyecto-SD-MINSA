#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
load_digemid.py  —  CAPA GOLD (carga de disponibilidad de medicamentos)
"""
import datetime as dt
import os
import boto3
import numpy as np
import pandas as pd
import psycopg2
from psycopg2.extras import execute_values
from psycopg2.extensions import register_adapter, AsIs

register_adapter(np.int64, lambda v: AsIs(int(v)))
register_adapter(np.float64, lambda v: AsIs(float(v)))

BUCKET = os.environ["S3_BUCKET"]
S3 = boto3.client("s3", region_name=os.getenv("AWS_DEFAULT_REGION", "us-east-1"))
DIGEMID_KEY = "silver/digemid/disponibilidad_eess.parquet"
RENI_KEY = "silver/renipress/establecimientos.parquet"

from gold_common import actualizar_coordenadas, cargar_en_transaccion, get_db_config, jlog
DB = get_db_config()
MESES = {1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril", 5: "Mayo", 6: "Junio",
         7: "Julio", 8: "Agosto", 9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre"}

def log(m):
    jlog(m, source="GOLD-DIGEMID")

def read_parquet_s3(key):
    local = "/tmp/" + os.path.basename(key)
    S3.download_file(BUCKET, key, local)
    return pd.read_parquet(local)

def ival(x): return int(x) if pd.notna(x) else None
def fval(x): return float(x) if pd.notna(x) else None

# ── Fases del loader (ver load_to_rds.py) ─────────────────────────────────────
def extract():
    dig = read_parquet_s3(DIGEMID_KEY)
    reni = read_parquet_s3(RENI_KEY)
    log(f"DIGEMID Silver: {len(dig):,} filas")
    dig["cod_norm"] = dig["codigo_renipress"].astype(str).str.lstrip("0")
    reni["cod_norm"] = reni["codigo_renipress"].astype(str).str.lstrip("0")
    return {"dig": dig, "reni": reni}

def stage_dimensions(cur, data):
    dig, reni = data["dig"], data["reni"]
    # 1) Asegurar establecimientos
    est = dig[["cod_norm", "establecimiento"]].drop_duplicates("cod_norm")
    reni_enr = reni.drop_duplicates("cod_norm")[["cod_norm", "clasificacion", "latitud", "longitud", "estado"]]
    est = est.merge(reni_enr, on="cod_norm", how="left")
    est["clasificacion"] = est["clasificacion"].fillna("SIN DATO")
    est["estado"] = est["estado"].fillna("SIN DATO")
    est = est.astype(object).where(pd.notnull(est), None)
    
    cur.execute("""
        CREATE TEMP TABLE tmp_est AS
        SELECT codigo_renipress, nombre, categoria, clasificacion, diresa, red, microred, altitud_msnm, latitud, longitud, estado 
        FROM dim_establecimiento WHERE 1=0;
    """)
    execute_values(cur,
        "INSERT INTO tmp_est "
        "(codigo_renipress,nombre,categoria,clasificacion,diresa,red,microred,"
        " altitud_msnm,latitud,longitud,estado) VALUES %s",
        [(r[0], r[1], "SIN DATO", r[2], "SIN DATO", "SIN DATO", "SIN DATO", None, r[3], r[4], r[5]) for r in est.itertuples(index=False, name=None)])
    cur.execute("""
        INSERT INTO dim_establecimiento (codigo_renipress, nombre, categoria, clasificacion, diresa, red, microred, altitud_msnm, latitud, longitud, estado)
        SELECT t.* FROM tmp_est t
        LEFT JOIN dim_establecimiento d ON t.codigo_renipress = d.codigo_renipress
        WHERE d.codigo_renipress IS NULL;
    """)
    actualizar_coordenadas(cur)
    cur.execute("DROP TABLE tmp_est;")

    # 2) Asegurar meses
    periodos = sorted(dig["periodo"].unique())
    rows_t = []
    for p in periodos:
        d = dt.date(int(p[:4]), int(p[4:6]), 1)
        rows_t.append((d, d.year, d.month, MESES[d.month], (d.month - 1) // 3 + 1))
        
    cur.execute("""
        CREATE TEMP TABLE tmp_tiempo AS 
        SELECT fecha, anio, mes, nombre_mes, trimestre FROM dim_tiempo WHERE 1=0;
    """)
    execute_values(cur,
        "INSERT INTO tmp_tiempo (fecha,anio,mes,nombre_mes,trimestre) VALUES %s", rows_t)
    cur.execute("""
        INSERT INTO dim_tiempo (fecha, anio, mes, nombre_mes, trimestre)
        SELECT t.* FROM tmp_tiempo t
        LEFT JOIN dim_tiempo d ON t.fecha = d.fecha
        WHERE d.fecha IS NULL;
    """)
    cur.execute("DROP TABLE tmp_tiempo;")

def stage_facts(cur, data):
    dig = data["dig"]
    # 3) Mapas
    cur.execute("SELECT codigo_renipress, id_establecimiento FROM dim_establecimiento")
    map_e = {r[0]: r[1] for r in cur.fetchall()}
    cur.execute("SELECT fecha, id_tiempo FROM dim_tiempo")
    map_t = {r[0]: r[1] for r in cur.fetchall()}

    # 4) Construir hechos
    cur.execute("DELETE FROM hecho_disponibilidad_medicamentos;")
    fact = []
    descartados = 0
    for r in dig.itertuples():
        id_e = map_e.get(r.cod_norm)
        fecha = dt.date(int(r.periodo[:4]), int(r.periodo[4:6]), 1)
        id_t = map_t.get(fecha)
        if id_e is None or id_t is None:
            descartados += 1
            continue
        fact.append((
            id_e, id_t, r.nomdisa,
            ival(r.total_productos), ival(r.sobrestock), ival(r.normostock),
            ival(r.substock), ival(r.desabastecido),
            fval(r.pct_disponibilidad), fval(r.pct_desabastecido), fval(r.pct_substock),
        ))
    execute_values(cur,
        "INSERT INTO hecho_disponibilidad_medicamentos "
        "(id_establecimiento,id_tiempo,departamento,total_productos,sobrestock,"
        " normostock,substock,desabastecido,pct_disponibilidad,pct_desabastecido,"
        " pct_substock) VALUES %s", fact, page_size=5000)
    log(f"Hechos insertados: {len(fact):,} (descartados {descartados})")
    if not len(fact):
        raise ValueError("Carga sin hechos. Se revierte la reposición para conservar la versión anterior.")
    return len(fact)

def summarize(cur):
    cur.execute("SELECT ROUND(AVG(pct_disponibilidad),1) FROM hecho_disponibilidad_medicamentos")
    log(f"Disponibilidad promedio: {cur.fetchone()[0]}%")

def main():
    data = extract()
    conn = psycopg2.connect(**DB)
    cargar_en_transaccion(conn, data, stage_dimensions, stage_facts, summarize)
    log("Capa Gold (DIGEMID) cargada con éxito.")

if __name__ == "__main__":
    main()