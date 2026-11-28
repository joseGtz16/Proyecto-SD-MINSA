"""Almacenamiento de objetos con API S3: Amazon S3 (nube pública) o SeaweedFS (nube privada).

Transparencia de acceso y ubicación: el código cliente es idéntico; solo cambia
la configuración de entorno:

    AWS_ENDPOINT_URL_S3=http://seaweedfs:8333   -> SeaweedFS   (sin la variable -> Amazon S3)
    AWS_CONFIG_FILE=.../aws/config          -> addressing_style = path (SeaweedFS)

boto3 >= 1.28 lee AWS_ENDPOINT_URL_S3 solo; por eso los scripts originales de src/
(que crean boto3.client("s3") sin parámetros) funcionan sin cambios en ambas nubes.
"""
from __future__ import annotations

import io
import os
from typing import List

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


def s3_client():
    endpoint = os.getenv("AWS_ENDPOINT_URL_S3") or None
    style = os.getenv("S3_ADDRESSING_STYLE", "path" if endpoint else "auto")
    return boto3.client("s3", endpoint_url=endpoint,
                        region_name=os.getenv("AWS_DEFAULT_REGION", "us-east-1"),
                        config=Config(s3={"addressing_style": style},
                                      retries={"max_attempts": 5, "mode": "standard"}))


def bucket() -> str:
    return os.environ["S3_BUCKET"]


def ensure_bucket(name: str) -> None:
    s3 = s3_client()
    try:
        s3.head_bucket(Bucket=name)
    except ClientError:
        s3.create_bucket(Bucket=name)


def list_keys(prefix: str, suffix: str = "") -> List[str]:
    s3 = s3_client()
    paginator = s3.get_paginator("list_objects_v2")
    return [o["Key"] for page in paginator.paginate(Bucket=bucket(), Prefix=prefix)
            for o in page.get("Contents", []) if o["Key"].lower().endswith(suffix)]


def put_bytes(key: str, body: bytes, content_type: str = "application/octet-stream") -> None:
    s3_client().put_object(Bucket=bucket(), Key=key, Body=body, ContentType=content_type)


def get_bytes(key: str) -> bytes:
    return s3_client().get_object(Bucket=bucket(), Key=key)["Body"].read()


def write_parquet(key: str, df) -> None:
    buf = io.BytesIO()
    df.to_parquet(buf, index=False)
    put_bytes(key, buf.getvalue())


def read_parquet(key: str):
    import pandas as pd

    return pd.read_parquet(io.BytesIO(get_bytes(key)))


def delete_prefix(prefix: str) -> int:
    s3 = s3_client()
    keys = list_keys(prefix)
    for i in range(0, len(keys), 1000):
        s3.delete_objects(Bucket=bucket(),
                          Delete={"Objects": [{"Key": k} for k in keys[i:i + 1000]]})
    return len(keys)
