"""Indicadores agregados por fuente, sin dependencia del padrón RENIPRESS."""
import io
import json
import os
from importlib import import_module

KEYS = {
    "sien_his": "silver/sien_his/atenciones_anemia.parquet",
    "digemid": "silver/digemid/disponibilidad_eess.parquet",
}


def aggregate(source, df):
    if df.empty:
        raise ValueError("Parquet sin datos")
    if source == "sien_his":
        df = df.assign(periodo=df.fecha.dt.strftime("%Y"), zona=df.departamento, grupo=df.grupo_edad)
        flag = df.es_anemia
    elif source == "digemid":
        df = df.assign(zona=df.nomdisa, grupo="establecimientos")
        if df.desabastecido.isna().any() or (df.desabastecido < 0).any():
            raise ValueError("Desabastecimiento ausente o negativo")
        flag = df.desabastecido > 0
    else:
        raise ValueError(source)
    keys = ["periodo", "zona", "grupo"]
    if df[keys].isna().any().any() or flag.isna().any():
        raise ValueError("Faltan dimensiones o indicadores")
    result = df.assign(casos=flag.astype(int)).groupby(keys, observed=True).agg(
        registros=("casos", "size"), casos=("casos", "sum"),
        establecimientos=("codigo_renipress", "nunique"),
    ).reset_index()
    if result.registros.sum() != len(df) or (result.casos > result.registros).any():
        raise ValueError("Fallo de conciliación")
    return result.to_dict("records")


def publish(source):
    import boto3
    import pandas as pd
    import psycopg2
    from psycopg2.extras import execute_values

    s3 = boto3.client("s3")
    bucket = os.environ["S3_BUCKET"]
    obj = s3.get_object(Bucket=bucket, Key=KEYS[source])
    cols = ["codigo_renipress"] + (
        ["fecha", "departamento", "grupo_edad", "es_anemia"] if source == "sien_his"
        else ["periodo", "nomdisa", "desabastecido"]
    )
    rows = aggregate(source, pd.read_parquet(io.BytesIO(obj["Body"].read()), columns=cols))
    config = import_module("03_gold.gold_common").get_db_config()
    conn = psycopg2.connect(**config, connect_timeout=25)
    try:
        with conn, conn.cursor() as cur:
            cur.execute("""CREATE TABLE IF NOT EXISTS minsa_resumen_fuentes (
                fuente varchar(16), periodo varchar(10), zona varchar(256), grupo varchar(64),
                registros bigint, casos bigint, establecimientos bigint, etag varchar(128))""")
            cur.execute("DELETE FROM minsa_resumen_fuentes WHERE fuente=%s", (source,))
            execute_values(cur, "INSERT INTO minsa_resumen_fuentes VALUES %s", [
                (source, r["periodo"], r["zona"], r["grupo"], r["registros"], r["casos"],
                 r["establecimientos"], obj["ETag"]) for r in rows
            ])
            cur.execute("SELECT SUM(registros) FROM minsa_resumen_fuentes WHERE fuente=%s", (source,))
            total = sum(r["registros"] for r in rows)
            if cur.fetchone()[0] != total:
                raise ValueError("Redshift no coincide con Silver")
    finally:
        conn.close()
    report = dict(source=source, silver=KEYS[source], etag=obj["ETag"],
                  modified=obj["LastModified"].isoformat(), rows=rows, total=total)
    s3.put_object(Bucket=bucket, Key=f"gold/resumen/{source}.json",
                  Body=json.dumps(report, ensure_ascii=False).encode(), ContentType="application/json")
    print(f"{source}: {total} registros conciliados en Redshift, {len(rows)} grupos")
