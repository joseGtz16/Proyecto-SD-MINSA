"""
config.py
Configuración central del paquete minsa_bronze.
Lee variables desde .env (o variables de entorno del contenedor Docker/Airflow).
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from dataclasses import dataclass, field
from typing import Literal

from dotenv import load_dotenv

load_dotenv()

# ─────────────────────────────────────────────
# AWS
# ─────────────────────────────────────────────
# Credenciales opcionales: en Lambda/Fargate llegan por IAM Role (cadena por
# defecto de boto3); en la nube privada son las de SeaweedFS. El endpoint S3 se
# resuelve por entorno (AWS_ENDPOINT_URL_S3), así este código no sabe si
# habla con Amazon S3 o con SeaweedFS -> transparencia de acceso y ubicación.
S3_BUCKET             = os.environ["S3_BUCKET"]

# ─────────────────────────────────────────────
# MODO MUESTRA (demo en la nube privada)
# ─────────────────────────────────────────────
# Limita el volumen descargado para que una corrida local tarde minutos:
# N recursos SIEN-HIS, los últimos N meses DIGEMID y N regiones por mes.
SAMPLE_MODE             = os.getenv("SAMPLE_MODE", "false").lower() in ("1", "true", "yes")
SAMPLE_SIEN_RESOURCES   = int(os.getenv("SAMPLE_SIEN_RESOURCES", "1"))
SAMPLE_DIGEMID_MONTHS   = int(os.getenv("SAMPLE_DIGEMID_MONTHS", "2"))
SAMPLE_DIGEMID_REGIONS  = int(os.getenv("SAMPLE_DIGEMID_REGIONS", "2"))

# ─────────────────────────────────────────────
# RUTAS LOCALES
# ─────────────────────────────────────────────
TEMP_DIR  = Path("/tmp/minsa_ingest")

# ─────────────────────────────────────────────
# Prefijos S3
# ─────────────────────────────────────────────
S3_PREFIX_SIEN_HIS  = "bronze/sien_his"
S3_PREFIX_RENIPRESS = "bronze/renipress"
S3_PREFIX_CIE10     = "bronze/cie10"
S3_PREFIX_DIGEMID   = "bronze/digemid"          # NUEVO

# ── H9: state por fuente para evitar race conditions entre las 4 Lambdas ──
# Cada Lambda lee/escribe SOLO su propio archivo: bronze/_state/{source}.json
# (antes era un único bronze/_state/state.json con last-write-wins).
S3_PREFIX_STATE_DIR = "bronze/_state"

def state_key(source: str) -> str:
    """Key del state.json individual de una fuente (cie10|renipress|sien_his|digemid)."""
    return f"{S3_PREFIX_STATE_DIR}/{source}.json"

# ─────────────────────────────────────────────
# URLs de fuentes
# ─────────────────────────────────────────────

# SIEN-HIS — metadata CKAN con todos los recursos
SIEN_HIS_PACKAGE_URL = (
    "https://www.datosabiertos.gob.pe/api/3/action/package_show"
    "?id=52526fd9-2abb-45a7-9f08-d4b27f454c43"
)

# Años a descargar: desde SIEN_HIS_START_YEAR (2024 por defecto) hasta el año en que se
# ejecuta. Se calcula en cada ejecución, así que en 2027 incluye 2027 sin tocar el código.
# SIEN_HIS_YEARS="2024,2025" fija una lista exacta y anula el rango.
def sien_his_target_years(today=None) -> set:
    explicit = os.getenv("SIEN_HIS_YEARS", "").strip()
    if explicit:
        return {int(y) for y in explicit.split(",") if y.strip()}
    start = int(os.getenv("SIEN_HIS_START_YEAR", "2024"))
    end = (today or datetime.now(timezone.utc)).year
    return set(range(start, max(start, end) + 1))


SIEN_HIS_TARGET_YEARS = sien_his_target_years()
SIEN_HIS_NAME_PATTERN = r"ni[ñn]os"   # regex case-insensitive

# RENIPRESS — API DKAN de SUSALUD (paginada)
RENIPRESS_API_URL   = "http://datos.susalud.gob.pe/api/action/datastore/search.json"
RENIPRESS_RESOURCE  = "8bb014bd-bb39-40d8-bfd7-0c8bcb4eb37d"
RENIPRESS_PAGE_SIZE = 1000

# CIE-10 — Excel estático MINSA/REUNIS
CIE10_EXCEL_URL = (
    "https://files.minsa.gob.pe/s/szimSEZTwFrQR25/download/CIE10_MINSA_OFICIAL.xlsx"
)

# DIGEMID — Disponibilidad de Productos Farmacéuticos por región  # NUEVO
DIGEMID_BASE_URL = (
    "https://www.digemid.minsa.gob.pe/webDigemid/"
    "disponibilidad-de-productos-farmaceuticos"
)

# HTTP timeout general
HTTP_TIMEOUT = 300


# ─────────────────────────────────────────────
# Dataclasses de fuentes
# ─────────────────────────────────────────────

@dataclass
class SienHisSource:
    type: Literal["sien_his"] = "sien_his"
    name: str = "SIEN_HIS"
    package_url: str = SIEN_HIS_PACKAGE_URL
    target_years: set = field(default_factory=lambda: SIEN_HIS_TARGET_YEARS)
    name_pattern: str = SIEN_HIS_NAME_PATTERN


@dataclass
class RenipressSource:
    type: Literal["renipress"] = "renipress"
    name: str = "RENIPRESS"
    api_url: str = RENIPRESS_API_URL
    resource_id: str = RENIPRESS_RESOURCE
    page_size: int = RENIPRESS_PAGE_SIZE


@dataclass
class Cie10Source:
    type: Literal["cie10"] = "cie10"
    name: str = "CIE10"
    url: str = CIE10_EXCEL_URL


@dataclass                                       # NUEVO
class DigemidSource:
    type: Literal["digemid"] = "digemid"
    name: str = "DIGEMID"
    base_url: str = DIGEMID_BASE_URL


# Lista de fuentes activas para el pipeline
SOURCES = [
    SienHisSource(),
    RenipressSource(),
    Cie10Source(),
    DigemidSource(),    # NUEVO
]
