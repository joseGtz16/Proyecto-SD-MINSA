#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
load_to_rds.py  —  CAPA GOLD (Modelo Estrella)   [v2: sin vacíos en dimensiones]
============================================================================
Lee las capas Silver desde S3, construye dimensiones + hecho y carga en
'minsa_dw'. Une SIEN con RENIPRESS por codigo RENIPRESS para traer lat/long.
Rellena textos de dimensión sin dato con 'SIN DATO' (las coordenadas se dejan
nulas porque no se pueden inventar).

EJECUTAR:
    docker compose run --rm airflow-scheduler python /opt/airflow/src/03_gold/load_to_rds.py
============================================================================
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
S3 = boto3.client(
    "s3",
    region_name=os.getenv("AWS_DEFAULT_REGION", "us-east-1"),
)
SIEN_KEY = "silver/sien_his/atenciones_anemia.parquet"
RENI_KEY = "silver/renipress/establecimientos.parquet"

# ── Plomería Gold->RDS (sin lógica de negocio): credenciales desde Secrets Manager ──
from gold_common import get_db_config, jlog
DB = get_db_config()

MESES = {1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril", 5: "Mayo", 6: "Junio",
         7: "Julio", 8: "Agosto", 9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre"}
REGIONES_CRITICAS = {"PUNO", "LORETO", "APURIMAC", "APURÍMAC", "MOQUEGUA",
                     "HUANCAVELICA", "CAJAMARCA", "AMAZONAS"}
SEVERIDAD = {"Normal": 0, "Anemia Leve": 1, "Anemia Moderada": 2, "Anemia Severa": 3}


def log(m):
    jlog(m, source="GOLD")


def read_parquet_s3(key):
    local = "/tmp/" + os.path.basename(key)
    S3.download_file(BUCKET, key, local)
    return pd.read_parquet(local)


# ── Fases del loader ──────────────────────────────────────────────────────────
# extract -> stage_dimensions -> (commit) -> stage_facts -> (commit) -> summarize
# main() las encadena igual que antes (Airflow/AWS). El gold-loader de la nube
# privada ejecuta stage_dimensions bajo un lock distribuido y stage_facts dentro
# de una transacción 2PC (services/gold-loader).

def extract():
    log("Leyendo capas Silver desde S3...")
    sien = read_parquet_s3(SIEN_KEY)
    reni = read_parquet_s3(RENI_KEY)
    log(f"  SIEN:      {len(sien):,} atenciones")
    log(f"  RENIPRESS: {len(reni):,} establecimientos")

    sien["cod_norm"] = sien["codigo_renipress"].astype(str).str.lstrip("0")
    reni["cod_norm"] = reni["codigo_renipress"].astype(str).str.lstrip("0")
    return {"sien": sien, "reni": reni}


def stage_dimensions(cur, data):
    sien, reni = data["sien"], data["reni"]
    tablas_a_truncar = ["hecho_atencion_anemia"]
    # Las dimensiones son COMPARTIDAS con los hechos de DCI y DIGEMID. Truncarlas las
    # renumera y deja huérfanos esos hechos si no se recargan en la misma corrida (pasa
    # en la nube privada, donde una corrida puede incluir solo algunas fuentes). Los
    # upserts de abajo ya son idempotentes, así que allí se desactiva con
    # GOLD_TRUNCATE_SHARED_DIMS=false. En AWS (default) el DAG recarga todo y se mantiene.
    if os.getenv("GOLD_TRUNCATE_SHARED_DIMS", "true").lower() in ("1", "true", "yes"):
        tablas_a_truncar += ["dim_tiempo", "dim_geografia", "dim_establecimiento", "dim_paciente"]
    for tabla in tablas_a_truncar:
        cur.execute(f"TRUNCATE TABLE {tabla};")

    # 1) dim_tiempo
    fechas = sorted(pd.Series(pd.to_datetime(sien["fecha"]).dt.date.unique()).tolist())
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

    # 2) dim_geografia
    geo = sien[["ubigeo", "departamento", "provincia", "distrito"]].drop_duplicates("ubigeo")
    cur.execute("""
        CREATE TEMP TABLE tmp_geografia AS
        SELECT ubigeo, departamento, provincia, distrito, region_critica FROM dim_geografia WHERE 1=0;
    """)
    execute_values(cur,
        "INSERT INTO tmp_geografia (ubigeo,departamento,provincia,distrito,region_critica) VALUES %s",
        [(r.ubigeo, r.departamento, r.provincia, r.distrito,
          str(r.departamento).upper() in REGIONES_CRITICAS) for r in geo.itertuples()])
    cur.execute("""
        INSERT INTO dim_geografia (ubigeo, departamento, provincia, distrito, region_critica)
        SELECT t.* FROM tmp_geografia t
        LEFT JOIN dim_geografia d ON t.ubigeo = d.ubigeo
        WHERE d.ubigeo IS NULL;
    """)
    cur.execute("DROP TABLE tmp_geografia;")

    # 3) dim_establecimiento (SIEN + RENIPRESS)
    est = (sien.sort_values("fecha")
                .groupby("cod_norm")
                .agg(nombre=("nombre_eess", "first"),
                     categoria=("categoria", "first"),
                     diresa=("diresa", "first"),
                     red=("red", "first"),
                     microred=("microred", "first"),
                     altitud_msnm=("altitud_msnm", "max"))
                .reset_index())
    reni_enr = reni.drop_duplicates("cod_norm")[
        ["cod_norm", "clasificacion", "latitud", "longitud", "estado"]]
    est = est.merge(reni_enr, on="cod_norm", how="left")
    est["clasificacion"] = est["clasificacion"].fillna("SIN DATO")
    est["estado"] = est["estado"].fillna("SIN DATO")
    n_coords = int(est["latitud"].notna().sum())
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
        [(r[0], r[1], r[2], r[7], r[3], r[4], r[5], r[6], r[8], r[9], r[10])
         for r in est.itertuples(index=False, name=None)])
    cur.execute("""
        INSERT INTO dim_establecimiento (codigo_renipress, nombre, categoria, clasificacion, diresa, red, microred, altitud_msnm, latitud, longitud, estado)
        SELECT t.* FROM tmp_est t
        LEFT JOIN dim_establecimiento d ON t.codigo_renipress = d.codigo_renipress
        WHERE d.codigo_renipress IS NULL;
    """)
    cur.execute("DROP TABLE tmp_est;")
    log(f"  dim_establecimiento: {len(est)} (con coords: {n_coords})")

    # 4) dim_paciente
    pac = sien[["sexo", "grupo_edad"]].drop_duplicates()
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
        WHERE d.sexo IS NULL;
    """)
    cur.execute("DROP TABLE tmp_paciente;")

    # 5) dim_diagnostico
    dx_list = sorted(sien["dx_anemia"].dropna().unique())
    cur.execute("""
        CREATE TEMP TABLE tmp_diagnostico AS
        SELECT dx_anemia, nivel_severidad, es_anemia FROM dim_diagnostico WHERE 1=0;
    """)
    execute_values(cur,
        "INSERT INTO tmp_diagnostico (dx_anemia,nivel_severidad,es_anemia) VALUES %s",
        [(dx, SEVERIDAD.get(dx, 9), dx != "Normal") for dx in dx_list])
    cur.execute("""
        INSERT INTO dim_diagnostico (dx_anemia, nivel_severidad, es_anemia)
        SELECT t.* FROM tmp_diagnostico t
        LEFT JOIN dim_diagnostico d ON t.dx_anemia = d.dx_anemia
        WHERE d.dx_anemia IS NULL;
    """)
    cur.execute("DROP TABLE tmp_diagnostico;")


def stage_facts(cur, data):
    sien = data["sien"]
    # Mapeo de Hechos
    cur.execute("SELECT fecha, id_tiempo FROM dim_tiempo")
    map_t = {r[0]: r[1] for r in cur.fetchall()}
    cur.execute("SELECT ubigeo, id_geografia FROM dim_geografia")
    map_g = {r[0]: r[1] for r in cur.fetchall()}
    cur.execute("SELECT codigo_renipress, id_establecimiento FROM dim_establecimiento")
    map_e = {r[0]: r[1] for r in cur.fetchall()}
    cur.execute("SELECT sexo, grupo_edad, id_paciente FROM dim_paciente")
    map_p = {(r[0], r[1]): r[2] for r in cur.fetchall()}
    cur.execute("SELECT dx_anemia, id_diagnostico FROM dim_diagnostico")
    map_d = {r[0]: r[1] for r in cur.fetchall()}

    log("Mapeando claves foraneas...")
    f = pd.DataFrame()
    f["id_tiempo"] = pd.to_datetime(sien["fecha"]).dt.date.map(map_t)
    f["id_establecimiento"] = sien["cod_norm"].map(map_e)
    f["id_geografia"] = sien["ubigeo"].map(map_g)
    f["id_diagnostico"] = sien["dx_anemia"].map(map_d)
    f["id_paciente"] = pd.Series(list(zip(sien["sexo"], sien["grupo_edad"], strict=True))).map(map_p)
    f["edad_meses"] = sien["edad_meses"].values
    f["hemoglobina"] = sien["hemoglobina"].values
    f["hbc_corregida"] = sien["hbc_corregida"].values
    f["flag_anemia"] = sien["es_anemia"].map(lambda b: 1 if b else 0).values
    for c in ["tuvo_cred", "recibio_hierro", "recibio_consejeria",
              "tiene_sis", "tiene_juntos", "tiene_qaliwarma"]:
        f[c] = sien[c].values

    keys = ["id_tiempo", "id_establecimiento", "id_geografia", "id_diagnostico", "id_paciente"]
    antes = len(f)
    f = f.dropna(subset=keys)
    for c in keys:
        f[c] = f[c].astype(int)
    f = f.astype(object).where(pd.notnull(f), None)
    log(f"Insertando {len(f):,} hechos (descartados {antes - len(f)} sin clave)...")

    execute_values(cur,
        "INSERT INTO hecho_atencion_anemia "
        "(id_tiempo,id_establecimiento,id_geografia,id_diagnostico,id_paciente,"
        " edad_meses,hemoglobina,hbc_corregida,flag_anemia,tuvo_cred,recibio_hierro,"
        " recibio_consejeria,tiene_sis,tiene_juntos,tiene_qaliwarma) VALUES %s",
        list(f.itertuples(index=False, name=None)), page_size=10000)
    return len(f)


def summarize(cur):
    for tbl in ["dim_tiempo", "dim_geografia", "dim_establecimiento",
                "dim_paciente", "dim_diagnostico", "hecho_atencion_anemia"]:
        cur.execute(f"SELECT count(*) FROM {tbl}")
        log(f"  {tbl:<24}: {cur.fetchone()[0]:>9,} filas")
    cur.execute("SELECT ROUND(100.0*SUM(flag_anemia)/COUNT(*),1) FROM hecho_atencion_anemia")
    log(f"  Tasa de anemia nacional: {cur.fetchone()[0]}%")


def main():
    data = extract()
    conn = psycopg2.connect(**DB)
    conn.autocommit = False
    cur = conn.cursor()
    log(f"Conectado a {DB['dbname']}@{DB['host']}")

    stage_dimensions(cur, data)
    conn.commit()
    stage_facts(cur, data)
    conn.commit()
    summarize(cur)

    cur.close()
    conn.close()
    log("Capa Gold (modelo estrella) cargada con exito.")


if __name__ == "__main__":
    main()