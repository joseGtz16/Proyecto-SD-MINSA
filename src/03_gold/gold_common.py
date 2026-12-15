#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gold_common.py  —  Plomería compartida de la capa Gold (Amazon Redshift Serverless).
NO contiene lógica de negocio. Aporta:
  - get_db_config(): credenciales del DWH desde AWS Secrets Manager
    (secreto 'minsa/dw-credentials') con fallback a variables de entorno.
    Forma idéntica al dict psycopg2 original — el mismo driver psycopg2 sirve
    para Redshift (protocolo PostgreSQL); SOLO cambian host, puerto y base.
  - jlog(): logging estructurado JSON (CloudWatch-friendly).

v3: Gold migró de RDS PostgreSQL (5432) a Redshift Serverless (5439). Las claves
preferidas en el secreto/entorno son REDSHIFT_*; se mantiene compatibilidad con
RDS_*/DW_* para que el modo local (compose.yaml) siga funcionando sin cambios.
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from functools import lru_cache
from typing import Dict

SECRET_NAME = os.getenv("DW_SECRET_NAME", "minsa/dw-credentials")

# Nube destino: "aws" (pública: Redshift + Secrets Manager) o "private"
# (nube privada local: PostgreSQL). El código de los loaders es el mismo.
DEPLOY_TARGET = os.getenv("DEPLOY_TARGET", "aws").lower()


def jlog(message: str, source: str = "GOLD", **kwargs) -> None:
    """Emite una línea de log como JSON puro (ingesta directa en CloudWatch)."""
    entry = {
        "timestamp": datetime.utcnow().isoformat() + "Z",
        "source": source,
        "message": message,
        **kwargs,
    }
    print(json.dumps(entry, ensure_ascii=False, default=str), flush=True)


@lru_cache(maxsize=1)
def _read_secret() -> Dict[str, str]:
    """Lee el secreto del DWH desde Secrets Manager (cacheado). {} si local/sin permisos."""
    if DEPLOY_TARGET == "private":
        return {}
    try:
        import boto3
        region = os.getenv("AWS_DEFAULT_REGION", "us-east-1")
        client = boto3.client("secretsmanager", region_name=region)
        raw = client.get_secret_value(SecretId=SECRET_NAME)["SecretString"]
        return json.loads(raw)
    except Exception as exc:  # noqa: BLE001 — local o sin permisos -> fallback a entorno
        jlog("Secrets Manager no disponible — usando variables de entorno", level="WARNING", error=str(exc))
        return {}


def get_db_config() -> Dict[str, str]:
    """
    Devuelve el dict de conexión psycopg2 al DWH (Redshift Serverless).
    Prioridad por campo: Secrets Manager > variable de entorno > default local.
    Acepta claves REDSHIFT_* (preferidas en v3), con fallback a RDS_*/DW_*.
    Puerto por defecto 5439 (Redshift); en local respeta el puerto provisto.
    """
    s = _read_secret()

    def pick(*keys: str, default: str = "") -> str:
        for k in keys:
            if s.get(k):
                return str(s[k])
        for k in keys:
            if os.getenv(k):
                return os.environ[k]
        return default

    return dict(
        host=pick("REDSHIFT_HOST", "RDS_HOST", "DW_HOST", default="postgres"),
        port=pick("REDSHIFT_PORT", "RDS_PORT", "DW_PORT", default="5439"),
        dbname=pick("REDSHIFT_DB", "RDS_DB", "DW_NAME", default="minsa_dw"),
        user=pick("REDSHIFT_USER", "RDS_USER", "DW_USER", default="airflow"),
        password=pick("REDSHIFT_PASSWORD", "RDS_PASSWORD", "DW_PASSWORD", default="airflow"),
        sslmode=os.getenv("DW_SSLMODE", "require"),
    )


def cargar_en_transaccion(conn, data, dimensiones, hechos, resumen):
    """En Redshift DELETE y la reposición deben confirmarse juntos."""
    try:
        with conn:
            with conn.cursor() as cur:
                dimensiones(cur, data)
                hechos(cur, data)
                resumen(cur)
    finally:
        conn.close()


def actualizar_coordenadas(cur):
    # Recuperar coordenadas cuando el EESS ya existía antes del corte RENIPRESS.
    cur.execute("""
        UPDATE dim_establecimiento
        SET latitud = t.latitud, longitud = t.longitud
        FROM tmp_est t
        WHERE dim_establecimiento.codigo_renipress = t.codigo_renipress
          AND t.latitud IS NOT NULL AND t.longitud IS NOT NULL
          AND (dim_establecimiento.latitud IS NULL OR dim_establecimiento.longitud IS NULL
               OR dim_establecimiento.latitud <> t.latitud OR dim_establecimiento.longitud <> t.longitud)
    """)
