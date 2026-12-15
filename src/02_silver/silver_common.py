#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
silver_common.py  —  Shim compartido para los jobs Silver en AWS Batch + Fargate
============================================================================
Aporta ÚNICAMENTE plomería; NO contiene lógica de negocio. Vive junto a los entrypoints silver_*.py dentro de la imagen Docker
(/opt/airflow/src/02_silver) y se importa igual en local y en Fargate.  

Tres responsabilidades:  
  1. resolve_args()      -> lee parámetros del job (--S3_BUCKET, --AWS_REGION,
                            y opcionales SIEN_*, DIGEMID_PERIODOS, GE_THRESHOLD)
                            desde variables de entorno (S3_BUCKET, AWS_DEFAULT_REGION, SIEN_*),
                            variables de entorno para ejecución local.
  2. make_s3_client()    -> cliente boto3. En Fargate usa el IAM Role de la tarea
                            (cadena de credenciales por defecto); en local usa
                            AWS_ACCESS_KEY_ID/SECRET si están presentes.
  3. run_quality_gate()  -> Quality Gate con Great Expectations sobre el
                            DataFrame Silver antes de escribirlo a Parquet.
                            Carga la suite JSON de expectations/<suite>.json.
                            Si la fracción de expectativas exitosas < umbral,
                            aborta el job (sys.exit(1)) y NO escribe Silver.

IMPORTANTE (AWS Batch + Fargate = Python 3.11): great_expectations, openpyxl,
pyarrow y beautifulsoup4 YA están instaladas vía requirements.txt del Dockerfile
(misma imagen que usa Airflow). No se usan parametros --additional-python-modules.       
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List


# ─────────────────────────────────────────────────────────────────────────────
# 1) Resolución de argumentos (100% por variables de entorno en Batch/Fargate)
# ─────────────────────────────────────────────────────────────────────────────
_OPTIONAL_ARGS = [
    "AWS_REGION", "SIEN_GRUPOS", "SIEN_ANIOS",
    "SIEN_DEPARTAMENTOS", "SIEN_DEPARTAMENTOS_DCI",
    "DIGEMID_PERIODOS", "GE_THRESHOLD",
]


def sien_anios(today=None) -> List[str]:
    """Años SIEN-HIS a procesar. SIEN_ANIOS="2024,2025" fija la lista exacta; sin ella,
    va de SIEN_START_YEAR (2024) al año de ejecución, igual que Bronze, así que un año
    nuevo se incorpora solo. Un año sin datos en Bronze solo registra 0 archivos."""
    explicit = os.getenv("SIEN_ANIOS", "").strip()
    if explicit:
        return [a.strip() for a in explicit.split(",") if a.strip()]
    start = int(os.getenv("SIEN_START_YEAR", "2024"))
    end = (today or datetime.now(timezone.utc)).year
    return [str(a) for a in range(start, max(start, end) + 1)]


def resolve_args() -> Dict[str, str]:
    """
    Devuelve un dict con los parámetros del job leídos de variables de entorno. Replica los nombres de las
    variables de entorno usadas por los scripts originales para no alterar su
    lógica (S3_BUCKET, AWS_DEFAULT_REGION, SIEN_*, DIGEMID_PERIODOS).
    """
    # AWS Batch + Fargate: la configuración llega 100% por variables de entorno
    # (S3_BUCKET, AWS_DEFAULT_REGION, SIEN_*, DIGEMID_PERIODOS, GE_THRESHOLD).
    resolved: Dict[str, str] = {}

    def pick(key: str, *env_aliases: str, default: str = "") -> str:
        if resolved.get(key):
            return resolved[key]
        for env in (key, *env_aliases):
            if os.getenv(env):
                return os.environ[env]
        return default

    out = {
        "S3_BUCKET": pick("S3_BUCKET"),
        "AWS_REGION": pick("AWS_REGION", "AWS_DEFAULT_REGION", default="us-east-1"),
        "SIEN_GRUPOS": pick("SIEN_GRUPOS", default="menores_5,ninos_5_11"),
        "SIEN_ANIOS": ",".join(sien_anios()),
        "SIEN_DEPARTAMENTOS": pick("SIEN_DEPARTAMENTOS", default="PUNO,LORETO,APURIMAC,MOQUEGUA"),
        "SIEN_DEPARTAMENTOS_DCI": pick("SIEN_DEPARTAMENTOS_DCI", default="HUANCAVELICA,CAJAMARCA,AMAZONAS"),
        "DIGEMID_PERIODOS": pick("DIGEMID_PERIODOS", default=""),
        "GE_THRESHOLD": pick("GE_THRESHOLD", default="1.0"),
    }
    if not out["S3_BUCKET"]:
        raise RuntimeError("S3_BUCKET es obligatorio (pásalo como --S3_BUCKET o variable de entorno).")
    # Reexponer en el entorno para que el código original que lee os.environ siga funcionando igual
    os.environ.setdefault("S3_BUCKET", out["S3_BUCKET"])
    os.environ.setdefault("AWS_DEFAULT_REGION", out["AWS_REGION"])
    for k in ("SIEN_GRUPOS", "SIEN_ANIOS", "SIEN_DEPARTAMENTOS", "SIEN_DEPARTAMENTOS_DCI", "DIGEMID_PERIODOS"):
        if out[k]:
            os.environ.setdefault(k, out[k])
    return out


# ─────────────────────────────────────────────────────────────────────────────
# 2) Cliente S3 (IAM Role de la tarea Fargate / claves explícitas en local)
# ─────────────────────────────────────────────────────────────────────────────
def make_s3_client(args: Dict[str, str] | None = None):
    import boto3
    region = (args or {}).get("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION", "us-east-1")
    ak = os.getenv("AWS_ACCESS_KEY_ID")
    sk = os.getenv("AWS_SECRET_ACCESS_KEY")
    if ak and sk:
        # Local / Docker: credenciales explícitas (idéntico a los scripts originales)
        return boto3.client("s3", aws_access_key_id=ak, aws_secret_access_key=sk, region_name=region)
    # Fargate: usar el IAM Role de la tarea (cadena de credenciales por defecto)
    return boto3.client("s3", region_name=region)


# ─────────────────────────────────────────────────────────────────────────────
# 3) Quality Gate con Great Expectations
# ─────────────────────────────────────────────────────────────────────────────
_SUITES_DIR = Path(__file__).resolve().parent / "expectations"


def _load_suite(suite_name: str) -> List[Dict[str, Any]]:
    path = _SUITES_DIR / f"{suite_name}.json"
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    return data.get("expectations", [])


def _log(msg: str) -> None:
    print(f"[GE] {msg}", flush=True)


def run_quality_gate(suite_name: str, df, threshold: float | None = None) -> None:
    """
    Valida `df` contra expectations/<suite_name>.json usando Great Expectations.
    Aborta el job (sys.exit(1)) si la fracción de expectativas exitosas < threshold.

    threshold por defecto: env/arg GE_THRESHOLD (1.0 = todas deben pasar).
    """
    if threshold is None:
        threshold = float(os.getenv("GE_THRESHOLD", "1.0"))

    if not 0 < threshold <= 1:
        raise ValueError("GE_THRESHOLD debe estar en (0, 1]")
    expectations = _load_suite(suite_name)
    _log(f"Suite '{suite_name}': {len(expectations)} expectativas | umbral={threshold} | filas={len(df)}")

    try:
        import great_expectations as ge  # noqa: WPS433
        dataset = ge.from_pandas(df)          # PandasDataset (GE 0.18.x, estable en Python 3.9)
        results = []
        for exp in expectations:
            etype = exp["expectation_type"]
            kwargs = exp.get("kwargs", {})
            method = getattr(dataset, etype, None)
            if not etype.startswith("expect_") or not callable(method):
                raise ValueError(f"Expectativa desconocida en {suite_name}: {etype}")
            res = method(**kwargs)
            ok = bool(res["success"])
            results.append(ok)
            flag = "PASS" if ok else "FAIL"
            _log(f"  [{flag}] {etype}({_short_kwargs(kwargs)})")
        _enforce(results, threshold, suite_name)
    except ImportError:
        # Fallback documentado (pandera-equivalente inline) si GE no está instalado.
        _log("great_expectations no disponible — usando validación de respaldo (pandera-equivalente).")
        _fallback_validation(suite_name, df, expectations, threshold)


def _short_kwargs(kwargs: Dict[str, Any]) -> str:
    return ", ".join(f"{k}={v}" for k, v in list(kwargs.items())[:2])


def _enforce(results: List[bool], threshold: float, suite_name: str) -> None:
    if not results:
        raise ValueError(f"Suite sin expectativas evaluables: {suite_name}")
    rate = sum(results) / len(results)
    _log(f"Resultado suite '{suite_name}': {sum(results)}/{len(results)} OK (tasa={rate:.2%})")
    if rate < threshold:
        _log(f"QUALITY GATE FALLIDO ({rate:.2%} < {threshold:.0%}) — NO se escribe Silver.")
        sys.exit(1)
    _log("QUALITY GATE SUPERADO.")


def _fallback_validation(suite_name, df, expectations, threshold) -> None:
    """Validación mínima sin GE: cubre los tipos de expectativa que usamos."""
    results = []
    for exp in expectations:
        etype = exp["expectation_type"]
        kw = exp.get("kwargs", {})
        col = kw.get("column")
        try:
            if etype == "expect_table_row_count_to_be_between":
                n = len(df)
                ok = (kw.get("min_value", 0) <= n) and (n <= kw.get("max_value", 10**12))
            elif etype == "expect_column_values_to_not_be_null":
                ok = df[col].notna().mean() >= kw.get("mostly", 1.0)
            elif etype == "expect_column_values_to_be_in_set":
                ok = df[col].isin(kw["value_set"]).mean() >= kw.get("mostly", 1.0)
            elif etype == "expect_column_values_to_be_between":
                s = df[col]
                lo = kw.get("min_value", s.min())
                hi = kw.get("max_value", s.max())
                ok = s.dropna().between(lo, hi).mean() >= kw.get("mostly", 1.0)
            elif etype == "expect_column_values_to_be_unique":
                ok = not df[col].dropna().duplicated().any()
            else:
                raise ValueError(f"Expectativa sin implementación local: {etype}")
            results.append(bool(ok))
            _log(f"  [{'PASS' if ok else 'FAIL'}] {etype}({col or ''})")
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"No se pudo evaluar {etype} en {suite_name}") from exc
    _enforce(results, threshold, suite_name)


def completed_digemid_keys(s3, bucket, keys):
    """El manifiesto Bronze se actualiza solo al completar todas las regiones del mes."""
    response = s3.get_object(Bucket=bucket, Key="bronze/_state/digemid.json")
    state = json.loads(response["Body"].read())
    months = set(state["ingested_months"])
    manifest = {month: set(files) for month, files in state.get("files_by_month", {}).items()
                if month in months}
    available = set(keys)
    for month, files in manifest.items():
        if not files or not files.issubset(available):
            raise ValueError(f"Manifiesto DIGEMID incompleto para {month}")
    # Compatibilidad con los meses anteriores al registro de archivos por mes.
    selected = []
    for key in keys:
        month = key.rsplit("_", 1)[-1][:-5]
        if month in months and (month not in manifest or key in manifest[month]):
            selected.append(key)
    return selected
