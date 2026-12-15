#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
load_digemid_detalle.py  —  CAPA GOLD (stock por medicamento)
============================================================================
Lee el Silver de detalle de medicamentos (y RENIPRESS para enriquecer), crea
la dim_medicamento, asegura establecimientos y meses, y carga
hecho_stock_medicamento en 'minsa_dw'. No borra las otras tablas.

EJECUTAR (después de crear las tablas con 06_medicamentos.sql):
    docker compose run --rm airflow-scheduler python /opt/airflow/src/03_gold/load_digemid_detalle.py
============================================================================
"""
import os
import datetime as dt

import boto3
import numpy as np
import pandas as pd
import psycopg2
from psycopg2.extras import execute_values
from psycopg2.extensions import register_adapter, AsIs

register_adapter(np.int64, lambda v: AsIs(int(v)))
register_adapter(np.float64, lambda v: AsIs(float(v)))
register_adapter(np.bool_, lambda v: AsIs(bool(v)))

BUCKET = os.environ["S3_BUCKET"]
S3 = boto3.client(
    "s3",
    region_name=os.getenv("AWS_DEFAULT_REGION", "us-east-1"),
)
STOCK_KEY = "silver/digemid/stock_medicamentos.parquet"
RENI_KEY = "silver/renipress/establecimientos.parquet"

from gold_common import actualizar_coordenadas, cargar_en_transaccion, get_db_config
DB = get_db_config()

MESES = {1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril", 5: "Mayo", 6: "Junio",
         7: "Julio", 8: "Agosto", 9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre"}


def log(m):
    print(f"[GOLD-MED] {m}", flush=True)


def read_parquet_s3(key):
    local = "/tmp/" + os.path.basename(key)
    S3.download_file(BUCKET, key, local)
    return pd.read_parquet(local)


def fv(x):
    return float(x) if pd.notna(x) else None


# ── Fases del loader (ver load_to_rds.py) ─────────────────────────────────────
def extract():
    med = read_parquet_s3(STOCK_KEY)
    reni = read_parquet_s3(RENI_KEY)
    log(f"Silver medicamentos: {len(med):,} filas")

    med["cod_norm"] = med["codigo_renipress"].astype(str).str.lstrip("0")
    reni["cod_norm"] = reni["codigo_renipress"].astype(str).str.lstrip("0")
    return {"med": med, "reni": reni}


def stage_dimensions(cur, data):
    med, reni = data["med"], data["reni"]
    # 1) dim_medicamento
    dm = med.drop_duplicates("codigo_med")[
        ["codigo_med", "nombre_med", "forma_farmaceutica", "categoria_med", "es_petitorio", "es_estrategico"]].copy()
    dm["es_hierro"] = dm["categoria_med"] == "Hierro"
    
    cur.execute("""
        CREATE TEMP TABLE tmp_medicamento AS
        SELECT codigo_med, nombre_med, forma_farmaceutica, categoria_med, es_hierro, es_petitorio, es_estrategico 
        FROM dim_medicamento WHERE 1=0;
    """)
    execute_values(cur,
        "INSERT INTO tmp_medicamento "
        "(codigo_med,nombre_med,forma_farmaceutica,categoria_med,es_hierro,es_petitorio,es_estrategico) "
        "VALUES %s",
        [(r.codigo_med, r.nombre_med, r.forma_farmaceutica, r.categoria_med,
          bool(r.es_hierro), bool(r.es_petitorio), bool(r.es_estrategico))
         for r in dm.itertuples()])
    cur.execute("""
        INSERT INTO dim_medicamento (codigo_med, nombre_med, forma_farmaceutica, categoria_med, es_hierro, es_petitorio, es_estrategico)
        SELECT t.* FROM tmp_medicamento t
        LEFT JOIN dim_medicamento d ON t.codigo_med = d.codigo_med
        WHERE d.codigo_med IS NULL;
    """)
    cur.execute("DROP TABLE tmp_medicamento;")
    log(f"dim_medicamento: {len(dm)} medicamentos")

    # 2) dim_establecimiento (nuevos, enriquecidos)
    est = med.drop_duplicates("cod_norm")[["cod_norm", "establecimiento"]]
    reni_enr = reni.drop_duplicates("cod_norm")[
        ["cod_norm", "clasificacion", "latitud", "longitud", "estado"]]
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
        [(r[0], r[1], "SIN DATO", r[2], "SIN DATO", "SIN DATO", "SIN DATO",
          None, r[3], r[4], r[5]) for r in est.itertuples(index=False, name=None)])
    cur.execute("""
        INSERT INTO dim_establecimiento (codigo_renipress, nombre, categoria, clasificacion, diresa, red, microred, altitud_msnm, latitud, longitud, estado)
        SELECT t.* FROM tmp_est t
        LEFT JOIN dim_establecimiento d ON t.codigo_renipress = d.codigo_renipress
        WHERE d.codigo_renipress IS NULL;
    """)
    actualizar_coordenadas(cur)
    cur.execute("DROP TABLE tmp_est;")

    # 3) dim_tiempo (mes -> primer día)
    periodos = sorted(med["periodo"].astype(str).unique())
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
    med = data["med"]
    # 4) Mapas
    cur.execute("SELECT codigo_med, id_medicamento FROM dim_medicamento")
    map_m = {r[0]: r[1] for r in cur.fetchall()}
    cur.execute("SELECT codigo_renipress, id_establecimiento FROM dim_establecimiento")
    map_e = {r[0]: r[1] for r in cur.fetchall()}
    cur.execute("SELECT fecha, id_tiempo FROM dim_tiempo")
    map_t = {r[0]: r[1] for r in cur.fetchall()}

    # 5) Hechos
    cur.execute("DELETE FROM hecho_stock_medicamento;")
    fact, descartados = [], 0
    for r in med.itertuples():
        id_e = map_e.get(r.cod_norm)
        id_m = map_m.get(r.codigo_med)
        p = str(r.periodo)
        id_t = map_t.get(dt.date(int(p[:4]), int(p[4:6]), 1))
        if id_e is None or id_m is None or id_t is None:
            descartados += 1
            continue
        ind = str(r.indicador or "").strip().upper()
        fact.append((
            id_e, id_t, id_m, r.departamento,
            fv(r.stock_total), fv(r.consumo_total), fv(r.cpa), fv(r.meses_cobertura),
            fv(r.precio_unitario), ind, 1 if ind == "DESABASTECIDO" else 0,
        ))
    execute_values(cur,
        "INSERT INTO hecho_stock_medicamento "
        "(id_establecimiento,id_tiempo,id_medicamento,departamento,stock_total,"
        " consumo_total,cpa,meses_cobertura,precio_unitario,indicador,flag_desabastecido)"
        " VALUES %s", fact, page_size=10000)
    log(f"Hechos insertados: {len(fact):,} (descartados {descartados})")
    if not len(fact):
        raise ValueError("Carga sin hechos. Se revierte la reposición para conservar la versión anterior.")
    return len(fact)


def summarize(cur):
    cur.execute("SELECT m.categoria_med, COUNT(*), "
                "ROUND(100.0*SUM(h.flag_desabastecido)/COUNT(*),1) "
                "FROM hecho_stock_medicamento h JOIN dim_medicamento m "
                "ON m.id_medicamento=h.id_medicamento GROUP BY m.categoria_med ORDER BY 2 DESC")
    log("Por categoría (registros, % desabastecido):")
    for cat, n, pct in cur.fetchall():
        log(f"   {cat}: {n} ({pct}% desabastecido)")


def main():
    data = extract()
    conn = psycopg2.connect(**DB)
    cargar_en_transaccion(conn, data, stage_dimensions, stage_facts, summarize)
    log("Capa Gold (stock de medicamentos) cargada con éxito.")

if __name__ == "__main__":
    main()