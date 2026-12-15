"""
storage/s3_client.py
Cliente S3 para el paquete minsa_bronze.
Responsabilidades:
  - Subir archivos raw (CSV, XLSX, JSON) sin transformación.
  - Leer y escribir el state.json incremental desde S3.
  - Verificar existencia de objetos.
  - Logging estructurado con StructuredLogger.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

import boto3
from botocore.exceptions import ClientError

from config import (
    S3_BUCKET,
    state_key,
)
from utils.logger import StructuredLogger

logger = StructuredLogger("S3Client")


def _get_client():
    """Cliente boto3; credenciales y endpoint salen del entorno (IAM Role, .env o SeaweedFS)."""
    return boto3.client("s3")


# ─────────────────────────────────────────────
# Subida de archivos
# ─────────────────────────────────────────────

def upload_file(local_path: Path, s3_key: str, metadata: Optional[Dict[str, str]] = None) -> str:
    """
    Sube un archivo local a S3 tal cual (sin transformación — Bronce raw).
    Devuelve el s3_uri completo.
    """
    s3 = _get_client()
    extra_args = {}
    if metadata:
        extra_args["Metadata"] = {k: str(v) for k, v in metadata.items()}

    with local_path.open("rb") as stream:
        extra_args.setdefault("Metadata", {})["sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
    s3.upload_file(
        str(local_path),
        S3_BUCKET,
        s3_key,
        ExtraArgs=extra_args if extra_args else None,
    )
    uri = f"s3://{S3_BUCKET}/{s3_key}"
    logger.info("Archivo subido a S3", s3_uri=uri, size_bytes=local_path.stat().st_size)
    return uri


def upload_bytes(content: bytes, s3_key: str, content_type: str = "text/csv",
                 metadata: Optional[Dict[str, str]] = None) -> str:
    """
    Sube bytes directamente a S3 (útil para CSVs en memoria).
    Devuelve el s3_uri completo.
    """
    s3 = _get_client()
    extra_args: Dict[str, Any] = {"ContentType": content_type}
    if metadata:
        extra_args["Metadata"] = {k: str(v) for k, v in metadata.items()}

    extra_args.setdefault("Metadata", {})["sha256"] = hashlib.sha256(content).hexdigest()
    s3.put_object(
        Bucket=S3_BUCKET,
        Key=s3_key,
        Body=content,
        **extra_args,
    )
    uri = f"s3://{S3_BUCKET}/{s3_key}"
    logger.info("Bytes subidos a S3", s3_uri=uri, size_bytes=len(content))
    return uri


# ─────────────────────────────────────────────
# State incremental
# ─────────────────────────────────────────────

def read_state(source: str) -> Dict[str, Any]:
    """
    Lee el state.json INDIVIDUAL de una fuente desde S3 (H9: un archivo por fuente,
    bronze/_state/{source}.json). Devuelve dict vacío si no existe (primera ejecución).

    Cada Lambda toca exclusivamente su propio archivo, por lo que las 4 fuentes
    pueden ejecutarse en paralelo sin colisiones (antes: un único state.json
    compartido con riesgo de last-write-wins).
    """
    s3 = _get_client()
    key = state_key(source)
    try:
        obj = s3.get_object(Bucket=S3_BUCKET, Key=key)
        state = json.loads(obj["Body"].read().decode("utf-8"))
        logger.info("State leído desde S3", key=key, source=source)
        return state
    except ClientError as e:
        if e.response["Error"]["Code"] in ("NoSuchKey", "404"):
            logger.info("State no existe aún — primera ejecución", source=source)
            return {}
        raise


def write_state(source: str, state: Dict[str, Any]) -> None:
    """Persiste el state.json individual de una fuente en S3 (bronze/_state/{source}.json)."""
    s3 = _get_client()
    key = state_key(source)
    state["_last_updated"] = datetime.utcnow().isoformat() + "Z"
    content = json.dumps(state, indent=2, ensure_ascii=False).encode("utf-8")
    s3.put_object(Bucket=S3_BUCKET, Key=key, Body=content, ContentType="application/json")
    logger.info("State guardado en S3", key=key, source=source)


# ─────────────────────────────────────────────
# Utilidades
# ─────────────────────────────────────────────

def key_exists(s3_key: str) -> bool:
    """Verifica si un objeto ya existe en S3."""
    s3 = _get_client()
    try:
        s3.head_object(Bucket=S3_BUCKET, Key=s3_key)
        return True
    except ClientError as exc:
        if exc.response["Error"]["Code"] in {"404", "NoSuchKey", "NotFound"}:
            return False
        raise
