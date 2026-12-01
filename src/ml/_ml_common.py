#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""_ml_common.py — utilidades compartidas para los scripts de ML (scikit-learn).

Los modelos se entrenan e infieren DENTRO del contenedor de Airflow (EC2
t3.small). No hay jobs asíncronos de SageMaker: los artefactos (.pkl /
encoders.json) se serializan con joblib y se suben/descargan de S3 en
memoria, sin escribir a disco del EC2 entre runs (el disco del contenedor
es efímero).
"""
from __future__ import annotations

import json
import os
from datetime import datetime

import boto3
import joblib

REGION = os.getenv("AWS_DEFAULT_REGION", "us-east-1")
BUCKET = os.environ["S3_BUCKET"]


def jlog(message, source="ML", **kw):
    print(json.dumps({"timestamp": datetime.utcnow().isoformat() + "Z",
                      "source": source, "message": message, **kw},
                     ensure_ascii=False, default=str), flush=True)


def s3():
    return boto3.client("s3", region_name=REGION)


def download_silver_parquet(key, local):
    """Descarga un Parquet de Silver a disco local (efímero) y lo carga."""
    s3().download_file(BUCKET, key, local)
    import pandas as pd
    return pd.read_parquet(local)


def version_tag():
    return os.getenv("ML_VERSION", datetime.utcnow().strftime("%Y%m%d"))


def load_model_from_s3(bucket, key):
    """Descarga un model.tar.gz (o .pkl) de S3 y lo carga con joblib."""
    import tarfile
    local_path = "/tmp/downloaded_model.tar.gz"
    s3().download_file(bucket, key, local_path)
    
    if key.endswith(".tar.gz"):
        with tarfile.open(local_path, "r:gz") as tar:
            tar.extractall(path="/tmp/extracted_model", filter="data")  # filter="data": rechaza rutas absolutas, ".." y enlaces (PEP 706, Python >= 3.11.4)
        
        # Buscar el archivo .pkl
        for root, _, files in os.walk("/tmp/extracted_model"):
            for file in files:
                if file.endswith((".pkl", ".joblib")):
                    return joblib.load(os.path.join(root, file))
        raise FileNotFoundError("No se encontró ningún .pkl en el tar.gz de SageMaker")
    else:
        # Backward compatibility para .pkl directos
        return joblib.load(local_path)


def get_latest_model_key(bucket, prefix):
    """
    Lista objetos S3 bajo `prefix` (convención models/<nombre>/YYYYMMDD/archivo.pkl)
    y devuelve la key .pkl más reciente según la fecha embebida en el path.
    Ignora artefactos que no terminen en .pkl (p.ej. encoders.json, inputs
    heredados de corridas anteriores).
    """
    paginator = s3().get_paginator("list_objects_v2")
    keys = [obj["Key"] for page in paginator.paginate(Bucket=bucket, Prefix=prefix)
            for obj in page.get("Contents", []) if obj["Key"].endswith(".tar.gz") or obj["Key"].endswith(".pkl")]
    if not keys:
        raise RuntimeError(
            f"No hay modelos (.tar.gz o .pkl) en s3://{bucket}/{prefix}. "
            "Ejecuta primero minsa_ml_train_dag desde la UI de Airflow.")

    def _date_of(key: str) -> str:
        # models/<nombre>/YYYYMMDD/archivo.pkl -> YYYYMMDD
        parts = key[len(prefix):].strip("/").split("/")
        return parts[0] if parts else ""

    return max(keys, key=_date_of)
