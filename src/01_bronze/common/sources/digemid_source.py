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
  - Primera ejecución: descarga todos los meses desde HISTORICAL_START hasta hoy.
  - Ejecuciones siguientes: solo descarga los meses nuevos aún no ingestados.
  - El estado se guarda en state["digemid"]["ingested_months"] (set de "YYYYMM").
"""
from __future__ import annotations

import re
from datetime import datetime
from dateutil.relativedelta import relativedelta
from typing import Any, Dict, List, Set, Tuple

import requests
from bs4 import BeautifulSoup
from tenacity import retry, stop_after_attempt, wait_exponential

from config import (
    S3_PREFIX_DIGEMID, HTTP_TIMEOUT, DIGEMID_BASE_URL,
    SAMPLE_MODE, SAMPLE_DIGEMID_MONTHS, SAMPLE_DIGEMID_REGIONS,
)
from storage.s3_client import upload_bytes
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

    Usa GET (no HEAD) porque DIGEMID bloquea solicitudes HEAD desde scripts.
    Solo incluye meses cuya página responda HTTP 200.
    """
    now = datetime.utcnow()
    pending = []

    current = HISTORICAL_START
    while current <= now:
        year  = current.year
        month = current.month
        ym    = f"{year}{month:02d}"

        if ym in already_ingested:
            logger.info(f"Mes {ym} ya ingestado, saltando.")
            current += relativedelta(months=1)
            continue

        page_url = _build_page_url(year, month)

        try:
            logger.info(
                f"Verificando disponibilidad: {MESES_ES[month]} {year}",
                url=page_url,
            )
            # DIGEMID bloquea HEAD; usamos GET con stream=True para no bajar todo el HTML
            resp = requests.get(
                page_url,
                headers=HEADERS,
                timeout=15,
                stream=True,
                allow_redirects=True,
            )
            resp.close()  # Liberar conexión sin leer el body completo

            if resp.status_code == 200:
                logger.info(f"Mes disponible: {MESES_ES[month]} {year}")
                pending.append((year, month, page_url))
            else:
                logger.info(
                    f"Mes no disponible ({resp.status_code}): "
                    f"{MESES_ES[month]} {year} — omitiendo."
                )
        except Exception as exc:  # noqa: BLE001 -- un mes no verificable se omite y se sigue con los demas (queda en el log)
            logger.warning(
                f"Error al verificar {MESES_ES[month]} {year}: {exc} — omitiendo."
            )

        current += relativedelta(months=1)

    return pending


def _scrape_excel_links(page_url: str) -> List[Dict[str, str]]:
    """
    Parsea la página HTML de DIGEMID, extrae los links de Excel
    y filtra SOLO las regiones críticas definidas en REGIONES_CRITICAS.
    """
    logger.info("Scrapeando página DIGEMID", url=page_url)
    resp = requests.get(page_url, headers=HEADERS, timeout=HTTP_TIMEOUT)
    resp.raise_for_status()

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


@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=30), reraise=True)
def _download_excel(url: str, region: str) -> bytes:
    """Descarga el Excel de una región específica con reintentos."""
    logger.info("Descargando Excel", region=region, url=url)
    resp = requests.get(url, headers=HEADERS, timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    size_mb = round(len(resp.content) / 1_048_576, 2)
    logger.info("Excel descargado", region=region, size_mb=size_mb)
    return resp.content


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

    try:
        excel_links = _scrape_excel_links(page_url)
    except Exception as exc:
        raise RuntimeError(
            f"No se pudo obtener links de DIGEMID para {year_month}: {exc}"
        ) from exc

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
                    "__source_region":       region,
                    "__source_url":          url,
                    "__year_month":          year_month,
                    "__criterio":            "ENDES2024_anemia_DCI_critica",
                },
            )

            uploaded.append({
                "region":  region,
                "s3_uri":  uri,
                "size_mb": round(len(excel_bytes) / 1_048_576, 2),
            })
            logger.info("Subido a S3", region=region, s3_key=s3_key)

        except Exception as exc:  # noqa: BLE001 -- se acumula el error por elemento y se continua; el llamador decide si el conjunto falla
            logger.error("Error al procesar región", region=region, error=str(exc))
            errors.append({"region": region, "error": str(exc)})

    return uploaded, errors


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

def run(state: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Punto de entrada para la ingesta DIGEMID.

    - Primera ejecución: descarga todos los meses desde HISTORICAL_START hasta hoy.
    - Ejecuciones siguientes: solo los meses nuevos no presentes en
      state["digemid"]["ingested_months"].
    """
    ingestion_ts = datetime.utcnow().isoformat() + "Z"

    # ── Recuperar meses ya ingestados desde el estado ──
    digemid_state    = state.get("digemid", {})
    already_ingested: Set[str] = set(digemid_state.get("ingested_months", []))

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

    for year, month, page_url in pending:
        year_month = f"{year}{month:02d}"
        logger.info(f"━━ Ingestando {MESES_ES[month]} {year} ━━")

        try:
            uploaded, errors = _ingest_month(year, month, page_url, ingestion_ts)

            if uploaded:
                all_uploaded.extend(uploaded)
                months_ingested.append(year_month)
                already_ingested.add(year_month)  # Actualizar en memoria
                logger.info(
                    f"Mes {year_month} completado: "
                    f"{len(uploaded)} subidos, {len(errors)} errores."
                )
            else:
                months_failed.append(year_month)
                logger.warning(f"Mes {year_month} sin archivos subidos.")

            all_errors.extend(errors)

        except Exception as exc:  # noqa: BLE001 -- se acumula el error por elemento y se continua; el llamador decide si el conjunto falla
            logger.error(f"Error fatal ingestando mes {year_month}: {exc}")
            all_errors.append({"year_month": year_month, "error": str(exc)})
            months_failed.append(year_month)

    if not all_uploaded:
        raise RuntimeError(
            f"No se pudo subir ningún archivo DIGEMID. Errores: {all_errors}"
        )

    # ── Persistir estado actualizado ──
    state_patch = {
        "ingested_months":    sorted(already_ingested),
        "last_ingested":      ingestion_ts,
        "total_files_in_s3":  len(already_ingested) * len(REGIONES_CRITICAS),
    }

    return {
        "source":            "DIGEMID",
        "status":            "success",
        "months_ingested":   months_ingested,
        "months_failed":     months_failed,
        "total_uploaded":    len(all_uploaded),
        "total_errors":      len(all_errors),
        "uploaded":          all_uploaded,
        "errors":            all_errors,
        "historical_start":  HISTORICAL_START.strftime("%Y-%m"),
    }, state_patch
