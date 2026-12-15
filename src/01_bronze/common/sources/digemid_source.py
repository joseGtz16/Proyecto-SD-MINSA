"""
sources/digemid_source.py
Ingesta de Disponibilidad de Productos Farmacéuticos desde DIGEMID/MINSA.

URL base: https://www.digemid.minsa.gob.pe/webDigemid/disponibilidad-de-productos-farmaceuticos/
Descarga los Excel de las regiones críticas por Anemia y DCI
según ENDES 2024 y los sube a S3 bajo: bronze/digemid/{año}/{mes}/{region}.xlsx

Regiones críticas seleccionadas (ENDES 2024):
  - Mayor Anemia:  Puno, Loreto, Apurímac, Moquegua
  - Mayor DCI:     Huancavelica, Cajamarca, Amazonas

Estrategia de ingesta:
  - Primera ejecución: descarga un lote desde HISTORICAL_START.
  - Ejecuciones siguientes: solo descarga los meses nuevos aún no ingestados.
  - El estado se guarda en state["digemid"]["ingested_months"] (set de "YYYYMM").
"""
from __future__ import annotations

import re
import os
import time
import zipfile
from io import BytesIO
import unicodedata
from datetime import datetime
from dateutil.relativedelta import relativedelta
from typing import Any, Dict, List, Set, Tuple

import requests
from bs4 import BeautifulSoup


from config import (
    S3_PREFIX_DIGEMID, DIGEMID_BASE_URL,
    SAMPLE_MODE, SAMPLE_DIGEMID_MONTHS, SAMPLE_DIGEMID_REGIONS,
)
from storage.s3_client import upload_bytes, key_exists
from utils.archive import MAX_DOWNLOAD, validate_archive
from utils.logger import StructuredLogger

logger = StructuredLogger("DigemidSource")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}

# ── Configuración histórica ───────────────────────────────────────────────────
# Mes de inicio de la ingesta histórica (inclusive)
HISTORICAL_START = datetime(2024, 1, 1)

# Meses en español para construir la URL de DIGEMID
MESES_ES = {
    1: "enero",    2: "febrero",  3: "marzo",    4: "abril",
    5: "mayo",     6: "junio",    7: "julio",     8: "agosto",
    9: "septiembre", 10: "octubre", 11: "noviembre", 12: "diciembre",
}

# ── Regiones críticas según ENDES 2024 ───────────────────────────────────────
REGIONES_CRITICAS = {
    "PUNO",
    "LORETO",
    "APURIMAC",
    "APURÍMAC",
    "MOQUEGUA",
    "HUANCAVELICA",
    "CAJAMARCA",
    "AMAZONAS",
}


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _es_region_critica(region_name: str) -> bool:
    """
    Verifica si el nombre de la región está en la lista de regiones críticas.
    Ignora números romanos y sufijos como 'I', 'II', 'III'.
    Ej: 'CAJAMARCA I', 'CAJAMARCA II' → True
    """
    nombre_limpio = re.sub(r"\s+(I{1,3}|IV|VI{0,3}|IX)$", "", region_name.strip())
    return nombre_limpio.strip() in REGIONES_CRITICAS


def _build_page_url(year: int, month: int) -> str:
    """
    Construye la URL de la página DIGEMID para el año y mes dados.
    Ej: .../2024/disponibilidad-de-productos-farmaceuticos-enero-2024/
    """
    mes_str = MESES_ES[month]
    return (
        f"{DIGEMID_BASE_URL}/{year}/"
        f"disponibilidad-de-productos-farmaceuticos-{mes_str}-{year}/"
    )


def _generate_pending_months(already_ingested: Set[str]) -> List[Tuple[int, int, str]]:
    """
    Genera la lista de (year, month, page_url) de todos los meses entre
    HISTORICAL_START y el mes actual que aún no han sido ingestados.

    No consulta HTTP durante la planificacion. El mes actual puede estar incompleto.
    """
    end = datetime.utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    current = HISTORICAL_START
    pending = []
    while current < end:
        if current.strftime("%Y%m") not in already_ingested:
            pending.append((current.year, current.month, _build_page_url(current.year, current.month)))
        current += relativedelta(months=1)
    return pending


class DigemidRateLimit(RuntimeError):
    """La fuente pidió detener la corrida hasta un nuevo intento manual."""


def _get(url, *, stream=False):
    # Separar peticiones. Un 429 termina el lote sin reintentar en caliente.
    time.sleep(7)
    response = requests.get(url, headers=HEADERS, timeout=(6, 55), stream=stream)
    if response.status_code == 429:
        logger.warning("DIGEMID limita solicitudes", retry_after=response.headers.get("Retry-After"))
    try:
        response.raise_for_status()
    except requests.HTTPError:
        if response.raw is not None:
            response.close()
        raise
    return response


def _scrape_excel_links(page_url: str) -> List[Dict[str, str]]:
    """
    Parsea la página HTML de DIGEMID, extrae los links de Excel
    y filtra SOLO las regiones críticas definidas en REGIONES_CRITICAS.
    """
    logger.info("Scrapeando página DIGEMID", url=page_url)
    resp = _get(page_url)

    soup = BeautifulSoup(resp.text, "html.parser")
    links   = []
    skipped = []

    for row in soup.select("table tr"):
        cells = row.find_all("td")
        if len(cells) < 2:
            continue

        region_name = cells[0].get_text(strip=True).upper()
        if not region_name:
            continue

        anchor = cells[1].find("a", href=True)
        if not anchor:
            continue

        href = anchor["href"]
        if not href.lower().endswith(".xlsx"):
            continue

        # Completar URL relativa con el dominio base de DIGEMID
        if href.startswith("/"):
            href = "https://www.digemid.minsa.gob.pe" + href

        if not _es_region_critica(region_name):
            skipped.append(region_name)
            continue

        region_slug = re.sub(r"[^A-Z0-9]", "_", region_name).strip("_")
        links.append({"region": region_name, "slug": region_slug, "url": href})

    logger.info(
        f"Regiones críticas encontradas: {len(links)} | "
        f"Regiones omitidas: {len(skipped)}",
        criticas=[lk["region"] for lk in links],
        omitidas=skipped,
    )
    return links


def _download_excel(url: str, region: str) -> bytes:
    """Descarga el Excel de una región específica."""
    logger.info("Descargando Excel", region=region, url=url)
    buffer = BytesIO()
    with _get(url, stream=True) as resp:
        for chunk in resp.iter_content(chunk_size=1024 * 1024):
            if buffer.tell() + len(chunk) > MAX_DOWNLOAD:
                raise ValueError("El XLSX supera el límite de descarga")
            buffer.write(chunk)
    with zipfile.ZipFile(buffer) as book:
        validate_archive(book)
        if "xl/workbook.xml" not in book.namelist():
            raise ValueError("DIGEMID no entregó un XLSX")
    return buffer.getvalue()


def _ingest_month(
    year: int,
    month: int,
    page_url: str,
    ingestion_ts: str,
) -> Tuple[List[Dict], List[Dict]]:
    """
    Descarga y sube a S3 todos los Excel de regiones críticas para un mes dado.
    Retorna (uploaded, errors).
    """
    year_month = f"{year}{month:02d}"

    excel_links = _scrape_excel_links(page_url)
    if not excel_links:
        logger.warning(
            f"Sin regiones críticas en la página de {MESES_ES[month]} {year}",
            url=page_url,
        )
        return [], []
    if SAMPLE_MODE:
        excel_links = excel_links[:SAMPLE_DIGEMID_REGIONS]

    uploaded: List[Dict] = []
    errors:   List[Dict] = []

    for item in excel_links:
        region = item["region"]
        slug   = item["slug"]
        url    = item["url"]

        s3_key = (
            f"{S3_PREFIX_DIGEMID}/{year}/{month:02d}/"
            f"{slug}_{year_month}.xlsx"
        )

        try:
            if key_exists(s3_key):
                uploaded.append({"region": region, "cached": True, "key": s3_key})
                continue
            excel_bytes = _download_excel(url, region)

            if len(excel_bytes) == 0:
                raise ValueError(f"Excel vacío para región {region}")

            uri = upload_bytes(
                content=excel_bytes,
                s3_key=s3_key,
                content_type=(
                    "application/vnd.openxmlformats-officedocument"
                    ".spreadsheetml.sheet"
                ),
                metadata={
                    "__ingestion_timestamp": ingestion_ts,
                    "__source_region":       unicodedata.normalize("NFKD", region).encode("ascii", "ignore").decode(),
                    "__source_url":          url,
                    "__year_month":          year_month,
                    "__criterio":            "ENDES2024_anemia_DCI_critica",
                },
            )

            uploaded.append({
                "region":  region,
                "s3_uri":  uri,
                "key": s3_key,
                "size_mb": round(len(excel_bytes) / 1_048_576, 2),
            })
            logger.info("Subido a S3", region=region, s3_key=s3_key)

        except Exception as exc:  # noqa: BLE001 -- se acumula el error por elemento y se continua; el llamador decide si el conjunto falla
            if isinstance(exc, requests.RequestException):
                raise
            logger.error("Error al procesar región", region=region, error=str(exc))
            errors.append({"region": region, "error": str(exc)})

    return uploaded, errors


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

def run(state: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Punto de entrada para la ingesta DIGEMID.

    - Primera ejecución: descarga un lote desde HISTORICAL_START.
    - Ejecuciones siguientes: solo los meses nuevos no presentes en
      state["digemid"]["ingested_months"].
    """
    ingestion_ts = datetime.utcnow().isoformat() + "Z"

    # ── Recuperar meses ya ingestados desde el estado ──
    digemid_state    = state.get("digemid", {})
    already_ingested: Set[str] = set(digemid_state.get("ingested_months", []))
    files_by_month = dict(digemid_state.get("files_by_month", {}))

    logger.info(
        f"Meses ya ingestados: {len(already_ingested)}",
        ingested=sorted(already_ingested),
        historical_start=HISTORICAL_START.strftime("%Y-%m"),
    )

    # ── Determinar qué meses hay que descargar ──
    pending = _generate_pending_months(already_ingested)
    if SAMPLE_MODE:
        pending = pending[-SAMPLE_DIGEMID_MONTHS:]
        logger.info("SAMPLE_MODE activo: meses DIGEMID limitados", total=len(pending))

    if not pending:
        logger.info("DIGEMID sin cambios — todos los meses ya están ingestados.")
        return {
            "source": "DIGEMID",
            "status": "skipped",
            "reason": "Todos los meses disponibles ya fueron ingestados.",
        }, {}

    logger.info(
        f"Meses pendientes de ingestar: {len(pending)}",
        meses=[f"{MESES_ES[m]}-{y}" for y, m, _ in pending],
    )

    # ── Procesar cada mes pendiente ──
    all_uploaded:     List[Dict] = []
    all_errors:       List[Dict] = []
    months_ingested:  List[str]  = []
    months_failed:    List[str]  = []

    limit = SAMPLE_DIGEMID_MONTHS if SAMPLE_MODE else max(1, int(os.getenv("DIGEMID_MONTHS_PER_RUN", "1")))
    for year, month, page_url in pending[:limit]:
        year_month = f"{year}{month:02d}"
        try:
            uploaded, errors = _ingest_month(year, month, page_url, ingestion_ts)
        except requests.RequestException as exc:
            ultimo_cerrado = (datetime.utcnow().replace(day=1) - relativedelta(months=1)).strftime("%Y%m")
            if year_month == ultimo_cerrado and getattr(exc.response, "status_code", None) == 404:
                logger.info("Mes aún no publicado por DIGEMID; se omite", year_month=year_month)
                continue
            if exc.response is not None and exc.response.status_code == 429 and not months_ingested:
                raise DigemidRateLimit("DIGEMID 429. Detener el lote y respetar Retry-After.") from exc
            all_errors.append({"year_month": year_month, "error": str(exc)})
            months_failed.append(year_month)
            break
        all_uploaded.extend(uploaded)
        if not uploaded or errors:
            months_failed.append(year_month)
            all_errors.extend(errors or [{"year_month": year_month, "error": "Sin Excel validos"}])
            break
        files_by_month[year_month] = sorted({item["key"] for item in uploaded})
        months_ingested.append(year_month)
        already_ingested.add(year_month)

    if not months_ingested:
        raise RuntimeError(f"DIGEMID pendiente: {all_errors}")

    state_patch = {
        "ingested_months": sorted(already_ingested),
        "files_by_month": files_by_month,
        "last_ingested": ingestion_ts,
    }
    return {
        "source": "DIGEMID",
        "status": "partial" if months_failed else "success",
        "months_ingested": months_ingested,
        "months_failed": months_failed,
        "remaining": len(pending) - len(months_ingested),
        "total_uploaded": sum(not item.get("cached") for item in all_uploaded),
        "uploaded": all_uploaded,
        "errors": all_errors,
    }, state_patch
