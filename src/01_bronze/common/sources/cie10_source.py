"""
sources/cie10_source.py
Ingesta del Catálogo CIE-10 desde MINSA/REUNIS con validación física en S3.

URL: https://files.minsa.gob.pe/s/szimSEZTwFrQR25/download/CIE10_MINSA_OFICIAL.xlsx

CORRECCIONES v2:
  - _file_exists_in_s3() eliminada: usaba boto3.client('s3') sin credenciales
    explícitas y tenía el bucket hardcodeado. Reemplazada por key_exists() del
    s3_client centralizado, que ya usa _get_client() con las credenciales del .env.
  - Import de boto3 y ClientError eliminados (ya no se necesitan aquí).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Tuple

import requests
from tenacity import retry, stop_after_attempt, wait_exponential

from config import CIE10_EXCEL_URL, S3_PREFIX_CIE10
from storage.s3_client import upload_bytes, key_exists
from utils.logger import StructuredLogger

logger = StructuredLogger("Cie10Source")


@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=30), reraise=True)
def _head_request() -> str:
    """
    Ejecuta HEAD request para obtener Last-Modified sin descargar el archivo.
    """
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        )
    }
    resp = requests.head(CIE10_EXCEL_URL, headers=headers, timeout=15, allow_redirects=True)
    resp.raise_for_status()
    last_modified = resp.headers.get("Last-Modified", "")
    logger.info("HEAD CIE-10", last_modified=last_modified, status=resp.status_code)
    return last_modified


@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=30), reraise=True)
def _download_excel() -> bytes:
    """Descarga el archivo Excel completo simulando un navegador."""
    logger.info("Descargando CIE-10 Excel", url=CIE10_EXCEL_URL)

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        )
    }

    resp = requests.get(CIE10_EXCEL_URL, headers=headers, timeout=45, allow_redirects=True)
    resp.raise_for_status()
    size_mb = round(len(resp.content) / 1_048_576, 2)
    logger.info("CIE-10 descargado", size_mb=size_mb)
    return resp.content


def run(state: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Punto de entrada para la ingesta CIE-10 con doble validación (Metadata + Física).

    Lógica de decisión:
      1. Compara Last-Modified remoto con el guardado en el state.
      2. Verifica físicamente si el archivo del día ya existe en S3
         usando key_exists() — el mismo cliente con credenciales del .env.
      3. Solo descarga si el archivo cambió O si desapareció del bucket.
    """
    ingestion_ts = datetime.utcnow().isoformat() + "Z"
    date_str     = datetime.utcnow().strftime("%Y%m%d")
    s3_key       = f"{S3_PREFIX_CIE10}/CIE10_MINSA_OFICIAL_{date_str}.xlsx"

    # 1. Consultar estado remoto
    remote_lm = _head_request()
    saved_lm  = state.get("cie10", {}).get("last_modified", "")

    # 2. Verificar existencia física en S3 con el cliente centralizado
    #    (usa las credenciales de AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY del .env)
    existe_en_s3 = key_exists(s3_key)

    # 3. Lógica de decisión híbrida
    if remote_lm and remote_lm == saved_lm and existe_en_s3:
        logger.info(
            "CIE-10 sin cambios y verificado en S3 — omitiendo",
            last_modified=remote_lm,
            s3_key=s3_key,
        )
        return {
            "source": "CIE10",
            "status": "skipped",
            "reason": f"Last-Modified sin cambio y verificado en S3 ({remote_lm})",
        }, {}

    if remote_lm and remote_lm == saved_lm and not existe_en_s3:
        logger.info(
            "CIE-10: El estado coincide pero el archivo fue borrado de S3. "
            "Forzando descarga.",
            s3_key=s3_key,
        )

    # 4. Descarga si cambió la fecha o si el archivo desapareció del bucket
    excel_bytes = _download_excel()

    if len(excel_bytes) == 0:
        raise RuntimeError("CIE-10: archivo descargado está vacío")

    uri = upload_bytes(
        content=excel_bytes,
        s3_key=s3_key,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        metadata={
            "__ingestion_timestamp": ingestion_ts,
            "__source_file":         "CIE10_MINSA_OFICIAL.xlsx",
            "__last_modified":       remote_lm,
        },
    )

    state_patch = {
        "last_modified": remote_lm,
        "last_ingested": ingestion_ts,
        "last_s3_key":   s3_key,
    }

    return {
        "source":  "CIE10",
        "status":  "success",
        "size_mb": round(len(excel_bytes) / 1_048_576, 2),
        "s3_uri":  uri,
    }, state_patch