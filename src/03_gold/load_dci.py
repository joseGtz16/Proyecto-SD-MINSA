#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
load_dci.py  —  CAPA GOLD (carga de desnutrición crónica - DCI)
"""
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
DCI_KEY = "silver/sien_his/evaluaciones_dci.parquet"
RENI_KEY = "silver/renipress/establecimientos.parquet"

from gold_common import actualizar_coordenadas, cargar_en_transaccion, get_db_config, jlog
DB = get_db_config()
MESES = {1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril", 5: "Mayo", 6: "Junio",
         7: "Julio", 8: "Agosto", 9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre"}

def log(m):
    jlog(m, source="GOLD-DCI")

def read_parquet_s3(key):
    local = "/tmp/" + os.path.basename(key)
    S3.download_file(BUCKET, key, local)
    return pd.read_parquet(local)

# ── Fases del loader (ver load_to_rds.py) ─────────────────────────────────────
def extract():
    dci = read_parquet_s3(DCI_KEY)
    reni = read_parquet_s3(RENI_KEY)
    log(f"DCI Silver: {len(dci):,} evaluaciones")
    dci["cod_norm"] = dci["codigo_renipress"].astype(str).str.lstrip("0")
    reni["cod_norm"] = reni["codigo_renipress"].astype(str).str.lstrip("0")
    return {"dci": dci, "reni": reni}

def stage_dimensions(cur, data):
    dci, reni = data["dci"], data["reni"]
    # 1) dim_geografia
    geo = dci[["ubigeo", "departamento", "provincia", "distrito"]].drop_duplicates("ubigeo")
    cur.execute("""
        CREATE TEMP TABLE tmp_geografia AS
        SELECT ubigeo, departamento, provincia, distrito, region_critica FROM dim_geografia WHERE 1=0;
    """)
    execute_values(cur,
        "INSERT INTO tmp_geografia (ubigeo,departamento,provincia,distrito,region_critica) VALUES %s",
        [(r.ubigeo, r.departamento, r.provincia, r.distrito, True) for r in geo.itertuples()])
    cur.execute("""
        INSERT INTO dim_geografia (ubigeo, departamento, provincia, distrito, region_critica)
        SELECT t.* FROM tmp_geografia t
        LEFT JOIN dim_geografia d ON t.ubigeo = d.ubigeo
        WHERE d.ubigeo IS NULL;
    """)
    cur.execute("DROP TABLE tmp_geografia;")

    # 2) dim_establecimiento
    est = (dci.sort_values("fecha").groupby("cod_norm")
              .agg(nombre=("nombre_eess", "first"), categoria=("categoria", "first"),
                   diresa=("diresa", "first"), red=("red", "first"),
                   microred=("microred", "first"), altitud_msnm=("altitud_msnm", "max"))
              .reset_index())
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
        [(r[0], r[1], r[2], r[7], r[3], r[4], r[5], r[6], r[8], r[9], r[10]) for r in est.itertuples(index=False, name=None)])
    cur.execute("""
        INSERT INTO dim_establecimiento (codigo_renipress, nombre, categoria, clasificacion, diresa, red, microred, altitud_msnm, latitud, longitud, estado)
        SELECT t.* FROM tmp_est t
        LEFT JOIN dim_establecimiento d ON t.codigo_renipress = d.codigo_renipress
        WHERE d.codigo_renipress IS NULL;
    """)
    actualizar_coordenadas(cur)
    cur.execute("DROP TABLE tmp_est;")

    # 3) dim_tiempo
    fechas = sorted(pd.Series(pd.to_datetime(dci["fecha"]).dt.date.unique()).tolist())
    cur.execute("""
        CREATE TEMP TABLE tmp_tiempo AS 
        SELECT fecha, anio, mes, nombre_mes, trimestre FROM dim_tiempo WHERE 1=0;
    """)
    execute_values(cur,
        "INSERT INTO tmp_tiempo (fecha,anio,mes,nombre_mes,trimestre) VALUES %s",
        [(d, d.year, d.month, MESES[d.month], (d.month - 1) // 3 + 1) for d in fechas])
    cur.execute("""
        INSERT INTO dim_tiempo (fecha, anio, mes, nombre_mes, trimestre)
        SELECT t.* FROM tmp_tiempo t
        LEFT JOIN dim_tiempo d ON t.fecha = d.fecha
        WHERE d.fecha IS NULL;
    """)
    cur.execute("DROP TABLE tmp_tiempo;")

    # 4) dim_paciente
    pac = dci[["sexo", "grupo_edad"]].drop_duplicates()
    cur.execute("""
        CREATE TEMP TABLE tmp_paciente AS
        SELECT sexo, grupo_edad FROM dim_paciente WHERE 1=0;
    """)
    execute_values(cur,
        "INSERT INTO tmp_paciente (sexo,grupo_edad) VALUES %s",
        [(r.sexo, r.grupo_edad) for r in pac.itertuples()])
    cur.execute("""
        INSERT INTO dim_paciente (sexo, grupo_edad)
        SELECT t.* FROM tmp_paciente t
        LEFT JOIN dim_paciente d ON t.sexo = d.sexo AND t.grupo_edad = d.grupo_edad
        WHERE d.id_paciente IS NULL;
    """)
    cur.execute("DROP TABLE tmp_paciente;")

def stage_facts(cur, data):
    dci = data["dci"]
    # 5) Mapas
    cur.execute("SELECT fecha, id_tiempo FROM dim_tiempo")
    map_t = {r[0]: r[1] for r in cur.fetchall()}
    cur.execute("SELECT ubigeo, id_geografia FROM dim_geografia")
    map_g = {r[0]: r[1] for r in cur.fetchall()}
    cur.execute("SELECT codigo_renipress, id_establecimiento FROM dim_establecimiento")
    map_e = {r[0]: r[1] for r in cur.fetchall()}
    cur.execute("SELECT sexo, grupo_edad, id_paciente FROM dim_paciente")
    map_p = {(r[0], r[1]): r[2] for r in cur.fetchall()}

    # 6) Construir hechos
    f = pd.DataFrame()
    f["id_tiempo"] = pd.to_datetime(dci["fecha"]).dt.date.map(map_t)
    f["id_establecimiento"] = dci["cod_norm"].map(map_e)
    f["id_geografia"] = dci["ubigeo"].map(map_g)
    f["id_paciente"] = pd.Series(list(zip(dci["sexo"], dci["grupo_edad"], strict=True))).map(map_p)
    f["dx_te"] = dci["dx_te"].values
    f["edad_meses"] = dci["edad_meses"].values
    f["peso"] = dci["peso"].values
    f["talla"] = dci["talla"].values
    f["z_talla_edad"] = dci["z_talla_edad"].values
    f["z_peso_edad"] = dci["z_peso_edad"].values
    f["z_peso_talla"] = dci["z_peso_talla"].values
    f["flag_dci"] = dci["es_dci"].map(lambda b: 1 if b else 0).values
    for c in ["tuvo_cred", "recibio_suplemento", "recibio_consejeria", "tiene_sis", "tiene_juntos", "tiene_qaliwarma"]:
        f[c] = dci[c].values

    keys = ["id_tiempo", "id_establecimiento", "id_geografia", "id_paciente"]
    antes = len(f)
    f = f.dropna(subset=keys)
    for c in keys:
        f[c] = f[c].astype(int)
    f = f.astype(object).where(pd.notnull(f), None)

    cur.execute("DELETE FROM hecho_evaluacion_dci;")
    execute_values(cur,
        "INSERT INTO hecho_evaluacion_dci "
        "(id_tiempo,id_establecimiento,id_geografia,id_paciente,dx_te,edad_meses,"
        " peso,talla,z_talla_edad,z_peso_edad,z_peso_talla,flag_dci,tuvo_cred,"
        " recibio_suplemento,recibio_consejeria,tiene_sis,tiene_juntos,tiene_qaliwarma)"
        " VALUES %s", list(f.itertuples(index=False, name=None)), page_size=10000)
    log(f"Hechos insertados: {len(f):,} (descartados {antes - len(f)} sin clave)")
    if not len(f):
        raise ValueError("Carga sin hechos. Se revierte la reposición para conservar la versión anterior.")
    return len(f)

def summarize(cur):
    cur.execute("SELECT ROUND(100.0*SUM(flag_dci)/COUNT(*),1) FROM hecho_evaluacion_dci")
    log(f"Tasa de desnutrición crónica: {cur.fetchone()[0]}%")

def main():
    data = extract()
    conn = psycopg2.connect(**DB)
    cargar_en_transaccion(conn, data, stage_dimensions, stage_facts, summarize)
    log("Capa Gold (DCI) cargada con éxito.")

if __name__ == "__main__":
    main()