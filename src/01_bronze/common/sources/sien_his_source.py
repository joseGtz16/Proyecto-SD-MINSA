"""
sources/sien_his_source.py
Ingesta de los ZIPs SIEN-HIS desde datosabiertos.gob.pe.
Filtrado exclusivo para poblaciones infantiles (Menores de 5 y 5-11 años), desde 2024 hasta el año actual.

CORRECCIONES v2:
  - Añadido key_exists() antes de upload_bytes() en _upload_csvs_from_extraction():
    si el CSV ya existe en S3 con esa key, se omite la subida y se loguea como
    skipped. Evita duplicados en reruns del mismo día sin cambiar la estructura
    de keys ni la firma de ninguna función.
"""
from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

import requests

from config import (
    S3_BUCKET,
    SIEN_HIS_PACKAGE_URL,
    SIEN_HIS_TARGET_YEARS,
    S3_PREFIX_SIEN_HIS,
    HTTP_TIMEOUT,
    TEMP_DIR,
    SAMPLE_MODE,
    SAMPLE_SIEN_RESOURCES,
)
from storage.s3_client import upload_bytes, key_exists
from utils.archive import MAX_DOWNLOAD, validate_archive
from utils.logger import StructuredLogger
from utils.temp_manager import ensure_clean_dir, cleanup_dir

logger = StructuredLogger("SienHisSource")

# ── CORRECCIÓN: Solo grupos infantiles autorizados ──
_GRUPO_MAP = {
    r"menores?\s+de\s+5": "menores_5",
    r"5[\s\-a]+11":       "ninos_5_11",
}


def _detect_grupo(name: str) -> str:
    """Detecta el grupo de edad a partir del nombre del recurso."""
    name_lower = name.lower()
    for pattern, grupo in _GRUPO_MAP.items():
        if re.search(pattern, name_lower):
            return grupo
    return "otros"


def _detect_year(name: str) -> str:
    """Extrae el año del nombre del recurso."""
    m = re.search(r"(20\d{2})", name)
    return m.group(1) if m else "unknown"


def _parse_timestamp(raw: str) -> str:
    """Normaliza el campo de fecha a ISO string."""
    m = re.search(r"(\d{2}/\d{2}/\d{4})\s*-\s*(\d{2}:\d{2})", raw)
    if m:
        date_str = m.group(1)
        time_str = m.group(2)
        try:
            dt = datetime.strptime(f"{date_str} {time_str}", "%m/%d/%Y %H:%M")
            return dt.isoformat()
        except ValueError:
            pass
    return raw.strip()


def _fetch_resources() -> List[Dict[str, Any]]:
    """Descarga el package_show de CKAN manejando la estructura real del JSON."""
    logger.info("Consultando package_show CKAN", url=SIEN_HIS_PACKAGE_URL)

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        )
    }

    resp = requests.get(SIEN_HIS_PACKAGE_URL, headers=headers, timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()

    if not data.get("success"):
        raise RuntimeError(f"CKAN package_show falló: {data}")

    result = data.get("result", [])
    if not result:
        raise RuntimeError("CKAN devolvió result vacío para SIEN-HIS")

    package_data = result[0] if isinstance(result, list) else result
    resources = package_data.get("resources", [])

    logger.info("Recursos crudos encontrados en CKAN", total=len(resources))
    return resources


def _filter_resources(resources: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Filtra recursos para dejar pasar ÚNICAMENTE menores_5 y ninos_5_11 de los años objetivo
    (desde 2024 hasta el año actual; ver config.sien_his_target_years).
    Bloquea explícitamente gestantes, adolescentes o cualquier otra categoría ajena.
    """
    filtered = []
    for r in resources:
        name = r.get("name", "")
        url  = r.get("url", "")
        if not url:
            continue

        name_lower = name.lower()

        # Validar años permitidos (rango dinámico: SIEN_HIS_TARGET_YEARS)
        has_target_year = any(int(y) in SIEN_HIS_TARGET_YEARS for y in re.findall(r"20\d{2}", name_lower))

        # El recurso debe ser de niños y no debe ser de gestantes ni adolescentes
        is_child_target = (
            "sien" in name_lower
            and "niño" in name_lower
            and "gestante" not in name_lower
            and "adolescente" not in name_lower
        )

        # Doble validación: Que el mapeo de regex reconozca el grupo específico
        grupo_detectado = _detect_grupo(name)

        if has_target_year and is_child_target and grupo_detectado != "otros":
            filtered.append(r)
            logger.info(
                "Recurso infantil aprobado",
                name=name,
                grupo=grupo_detectado,
                year=_detect_year(name),
            )
        else:
            logger.debug("Recurso omitido por fuera del alcance infantil", name=name)

    logger.info("Total de recursos validados para descarga", total=len(filtered))
    return filtered


def _should_download(resource: Dict[str, Any], state: Dict[str, Any]) -> Tuple[bool, str]:
    """Compara timestamps para descarga incremental."""
    rid      = resource["id"]
    raw_ts   = resource.get("revision_timestamp") or resource.get("last_modified") or ""
    new_ts   = _parse_timestamp(raw_ts)
    saved_ts = state.get("sien_his", {}).get(rid, "")

    if new_ts != saved_ts:
        logger.info("Cambio detectado — descargando", resource_id=rid, saved=saved_ts, new=new_ts)
        return True, new_ts

    logger.info("Sin cambios — omitiendo", resource_id=rid, timestamp=saved_ts)
    return False, new_ts


def _download_and_extract(url: str, tmp_dir: Path) -> Path:
    """Descarga el ZIP en bloques de 5MB con barra de progreso para evitar congelamientos."""
    logger.info("Iniciando descarga de recurso SIEN-HIS", url=url)

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        )
    }

    resp = requests.get(url, headers=headers, timeout=HTTP_TIMEOUT, stream=True)
    resp.raise_for_status()

    try:
        total_size = int(resp.headers.get('content-length', 0))
    except (ValueError, TypeError):
        total_size = 0

    zip_buffer        = io.BytesIO()
    bytes_descargados = 0
    chunk_size        = 5 * 1024 * 1024  # Bloques estables de 5 MB

    logger.info("Descargando flujo de datos...", chunk_size_mb=5)

    for chunk in resp.iter_content(chunk_size=chunk_size):
        if chunk:
            if bytes_descargados + len(chunk) > MAX_DOWNLOAD:
                resp.close()
                raise ValueError("El ZIP de SIEN-HIS supera el límite de descarga")
            zip_buffer.write(chunk)
            bytes_descargados += len(chunk)

            mb_actuales = round(bytes_descargados / (1024 * 1024), 1)

            if total_size > 0:
                total_mb   = round(total_size / (1024 * 1024), 1)
                porcentaje = round((bytes_descargados / total_size) * 100, 1)
                logger.info(f"-> Progreso: {mb_actuales} MB / {total_mb} MB ({porcentaje}%)")
            else:
                logger.info(f"-> Progreso: {mb_actuales} MB descargados...")

    zip_bytes = zip_buffer.getvalue()
    logger.info("ZIP descargado por completo", size_mb=round(len(zip_bytes) / 1_048_576, 2))

    extract_dir = tmp_dir / "extracted"
    extract_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        validate_archive(zf)
        zf.extractall(extract_dir)
        members = zf.namelist()

    logger.info("ZIP extraído en entorno temporal con éxito", members=len(members))
    return extract_dir


def _upload_csvs_from_extraction(
    extract_dir: Path,
    grupo: str,
    year: str,
    ingestion_ts: str,
) -> List[str]:
    """
    Busca dinámicamente las carpetas Hb y Pt (rglob) y sanea los nombres de archivo
    en los metadatos para erradicar errores ASCII no compatibles con AWS S3.

    Antes de subir cada CSV verifica con key_exists() si ya existe en S3.
    Si existe, lo omite y lo registra como skipped en el log — sin re-subir
    el mismo contenido con metadatos de ingesta distintos.
    """
    uris = []

    for subfolder in ["Hb", "Pt"]:
        matching_dirs = [p for p in extract_dir.rglob("*") if p.is_dir() and p.name == subfolder]

        if not matching_dirs:
            logger.info(f"Carpeta '{subfolder}' no incluida en este recurso por diseño de origen")
            continue

        folder_path = matching_dirs[0]
        csv_files   = list(folder_path.glob("*.csv"))

        if not csv_files:
            logger.info(f"Carpeta '{subfolder}' detectada pero vacía (0 CSVs)")
            continue

        logger.info(f"CSVs detectados en carpeta {subfolder}", total=len(csv_files))

        for csv_path in csv_files:
            if csv_path.stat().st_size == 0:
                continue

            csv_bytes = csv_path.read_bytes()
            s3_key    = f"{S3_PREFIX_SIEN_HIS}/{grupo}/{year}/{subfolder}/{csv_path.name}"

            # Guardia anti-duplicado: omitir si el archivo ya existe en S3
            if key_exists(s3_key):
                logger.info(
                    "CSV ya existe en S3 — omitiendo subida",
                    s3_key=s3_key,
                )
                uris.append(f"s3://{S3_BUCKET}/{s3_key}")  # lo contamos como procesado
                continue

            # Saneamiento estricto ASCII para evitar rechazos por la 'ñ' en metadatos S3
            clean_source_file = csv_path.name.replace("ñ", "n").replace("Ñ", "N")
            clean_source_file = clean_source_file.replace("í", "i").replace("ó", "o").replace("á", "a")
            clean_source_file = clean_source_file.encode("ascii", "ignore").decode("ascii")

            uri = upload_bytes(
                content=csv_bytes,
                s3_key=s3_key,
                content_type="text/csv",
                metadata={
                    "__ingestion_timestamp": ingestion_ts,
                    "__source_file":         clean_source_file,
                    "__grupo":               grupo,
                    "__year":                year,
                    "__carpeta":             subfolder,
                },
            )
            uris.append(uri)

    return uris


def run(state: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Punto de entrada estructurado para la ingesta SIEN-HIS infantil."""
    ingestion_ts = datetime.utcnow().isoformat() + "Z"
    tmp_dir      = ensure_clean_dir(TEMP_DIR / "sien_his")

    resources = _fetch_resources()
    filtered  = _filter_resources(resources)
    if SAMPLE_MODE:
        # Prioriza el año más reciente y menores_5: es lo que Silver procesa por defecto.
        filtered = sorted(
            filtered,
            key=lambda r: (_detect_year(r.get("name", "")), _detect_grupo(r.get("name", "")) == "menores_5"),
            reverse=True,
        )[:SAMPLE_SIEN_RESOURCES]
        logger.info("SAMPLE_MODE activo: recursos SIEN-HIS limitados", total=len(filtered))

    total_uris: List[str]       = []
    skipped                     = 0
    errors: List[Dict]          = []
    state_patch: Dict[str, str] = {}

    for resource in filtered:
        name  = resource.get("name", "")
        url   = resource.get("url", "")
        rid   = resource["id"]
        grupo = _detect_grupo(name)
        year  = _detect_year(name)

        should_dl, new_ts = _should_download(resource, state)
        if not should_dl:
            skipped += 1
            continue

        try:
            extract_dir = _download_and_extract(url, tmp_dir / rid)
            uris        = _upload_csvs_from_extraction(extract_dir, grupo, year, ingestion_ts)
            if not uris:
                raise ValueError("Recurso SIEN-HIS sin CSV utilizables")
            total_uris.extend(uris)
            state_patch[rid] = new_ts
            cleanup_dir(extract_dir)
            logger.info("Recurso infantil inyectado con éxito", name=name, csvs_subidos=len(uris))

        except Exception as exc:  # noqa: BLE001 -- se acumula el error por elemento y se continua; el llamador decide si el conjunto falla
            logger.error("Error procesando recurso", name=name, error=str(exc))
            errors.append({"resource": name, "error": str(exc)})

    cleanup_dir(tmp_dir)

    summary = {
        "source":         "SIEN_HIS",
        "status":         "success" if not errors else "partial",
        "files_uploaded": len(total_uris),
        "skipped":        skipped,
        "errors":         errors,
        "s3_uris":        total_uris,
    }
    return summary, state_patch