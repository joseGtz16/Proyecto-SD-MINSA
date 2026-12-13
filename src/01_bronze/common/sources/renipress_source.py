"""
sources/renipress_source.py
Ingesta del RENIPRESS desde la API DKAN de SUSALUD.

API: http://datos.susalud.gob.pe/api/action/datastore/search.json
Resource ID: 8bb014bd-bb39-40d8-bfd7-0c8bcb4eb37d

Flujo:
  1. Consulta total de registros (limit=1).
  2. Compara con el total guardado en state → si igual, omite.
  3. Pagina la API hasta descargar todos los registros.
  4. Serializa cada página como JSON Lines (NDJSON) y sube a S3.

Estructura S3:
  bronze/renipress/renipress_{YYYYMMDD}.ndjson

CORRECCIONES v2:
  - Añadida guardia key_exists() antes de subir: si el archivo del día ya
    existe en S3 Y el total de registros cambió (rerun en el mismo día con
    datos actualizados), se genera una key con sufijo horario para no
    sobreescribir el archivo anterior silenciosamente.
  - El state guarda también last_s3_key para auditoría.

CORRECCIONES v3:
  - Recuperación ante borrado manual: si el state dice "sin cambios" pero
    last_s3_key ya no existe en S3, fuerza la re-descarga en lugar de
    retornar "skipped". Cubre el escenario en que el archivo fue borrado
    a mano sin tocar el state.json.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Tuple

import requests
from tenacity import retry, stop_after_attempt, wait_exponential

from config import (
    RENIPRESS_API_URL,
    RENIPRESS_RESOURCE,
    RENIPRESS_PAGE_SIZE,
    S3_PREFIX_RENIPRESS,
)
from storage.s3_client import upload_bytes, key_exists
from utils.logger import StructuredLogger

logger = StructuredLogger("RenipressSource")



@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=30), reraise=True)
def _fetch_page(offset: int, limit: int) -> Dict[str, Any]:
    """Descarga una página de la API DKAN con reintentos."""
    params = {
        "resource_id": RENIPRESS_RESOURCE,
        "limit":        limit,
        "offset":       offset,
    }
    resp = requests.get(RENIPRESS_API_URL, params=params, timeout=(5, 30))
    resp.raise_for_status()
    data = resp.json()

    if not data.get("success"):
        raise RuntimeError(f"DKAN API error: {data}")

    return data["result"]


def _get_remote_total() -> int:
    """Obtiene el total de registros con una petición liviana (limit=1)."""
    result = _fetch_page(offset=0, limit=1)
    total = int(result.get("total", 0))
    logger.info("Total remoto RENIPRESS", total=total)
    return total


def _iter_all_pages() -> List[Dict[str, Any]]:
    """Itera todas las páginas y devuelve todos los registros."""
    offset = 0
    all_records: List[Dict[str, Any]] = []
    total = None

    while True:
        result = _fetch_page(offset=offset, limit=RENIPRESS_PAGE_SIZE)
        total  = total or int(result.get("total", 0))
        page   = result.get("records", [])

        if not page:
            break

        all_records.extend(page)
        logger.info(
            "Página descargada",
            offset=offset,
            page_rows=len(page),
            total_so_far=len(all_records),
        )

        offset += len(page)
        if offset >= total:
            break

    logger.info("Descarga completa RENIPRESS", total_records=len(all_records))
    return all_records


def _build_s3_key(date_str: str, ingestion_ts: str) -> str:
    """
    Construye la key S3 para el archivo del día.

    Si la key base (renipress_{YYYYMMDD}.ndjson) ya existe en el bucket,
    añade un sufijo horario (HHmm) para no sobreescribir el contenido
    previo del mismo día en un rerun.

    Ejemplo de key con sufijo: renipress_20260610_1423.ndjson
    """
    base_key = f"{S3_PREFIX_RENIPRESS}/renipress_{date_str}.ndjson"

    if not key_exists(base_key):
        return base_key

    # El archivo del día ya existe → usar sufijo horario para preservarlo
    hour_suffix = ingestion_ts[11:16].replace(":", "")   # "HH:MM" → "HHMM"
    suffixed_key = f"{S3_PREFIX_RENIPRESS}/renipress_{date_str}_{hour_suffix}.ndjson"
    logger.info(
        "Key base ya existe en S3 — usando key con sufijo horario para evitar sobreescritura",
        base_key=base_key,
        new_key=suffixed_key,
    )
    return suffixed_key


def run(state: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Punto de entrada para la ingesta RENIPRESS.
    Devuelve (result_summary, updated_state_patch).
    """
    ingestion_ts = datetime.utcnow().isoformat() + "Z"

    # ── Lógica incremental por total de registros ──
    snapshot = state.get("renipress", {})
    if snapshot.get("source_mode") == "manual":
        key = snapshot["last_s3_key"]
        if not key.startswith(S3_PREFIX_RENIPRESS + "/") or not key_exists(key):
            raise RuntimeError("Corte manual ausente. Repetir la importacion de RENIPRESS.")
        return {"source": "RENIPRESS", "status": "skipped", "reason": "manual",
                "snapshot": snapshot["snapshot"], "records": snapshot["total_records"], "key": key}, {}
    remote_total = _get_remote_total()
    saved_total  = state.get("renipress", {}).get("total_records")
    last_s3_key  = state.get("renipress", {}).get("last_s3_key", "")

    if saved_total is not None and int(saved_total) == remote_total:
        # El total no cambió, pero verificamos que el archivo siga existiendo
        # físicamente en S3 — puede haber sido borrado manualmente sin tocar el state
        if not last_s3_key or not key_exists(last_s3_key):
            logger.info(
                "RENIPRESS: total sin cambios pero archivo borrado de S3 — forzando re-descarga",
                missing_key=last_s3_key,
            )
            # Continúa al bloque de descarga
        else:
            logger.info("RENIPRESS sin cambios y verificado en S3 — omitiendo", total=remote_total)
            return {
                "source": "RENIPRESS",
                "status": "skipped",
                "reason": f"total_records sin cambio ({remote_total}) y archivo verificado en S3",
            }, {}

    # ── Descarga completa ──
    records = _iter_all_pages()

    if len(records) != remote_total:
        raise RuntimeError(f"RENIPRESS incompleto: {len(records)} de {remote_total}")
    if not records:
        raise RuntimeError("RENIPRESS: API devolvió 0 registros")

    # ── Serializar como JSON Lines (NDJSON) — sin transformación ──
    lines = []
    for rec in records:
        rec["__ingestion_timestamp"] = ingestion_ts
        rec["__source_file"]         = "renipress_api_dkan"
        lines.append(json.dumps(rec, ensure_ascii=False))

    ndjson_bytes = ("\n".join(lines) + "\n").encode("utf-8")

    # ── Determinar key S3 evitando sobreescritura silenciosa ──
    date_str = datetime.utcnow().strftime("%Y%m%d")
    s3_key   = _build_s3_key(date_str, ingestion_ts)

    uri = upload_bytes(
        content=ndjson_bytes,
        s3_key=s3_key,
        content_type="application/x-ndjson",
        metadata={
            "__ingestion_timestamp": ingestion_ts,
            "__total_records":       str(len(records)),
        },
    )

    state_patch = {
        "total_records": remote_total,
        "last_ingested": ingestion_ts,
        "last_s3_key":   s3_key,
    }

    return {
        "source":   "RENIPRESS",
        "status":   "success",
        "records":  len(records),
        "s3_uri":   uri,
    }, state_patch
