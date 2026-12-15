"""
audit/audit_logger.py
Registra la ejecución del pipeline en S3 como JSON estructurado.
Cada ejecución genera un archivo:
  bronze/_audit/{YYYY}/{MM}/{DD}/run_{pipeline_name}_{execution_id}.json
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List

from config import S3_BUCKET
from storage.s3_client import _get_client
from utils.logger import StructuredLogger

logger = StructuredLogger("AuditLogger")

S3_AUDIT_PREFIX = "bronze/_audit"


def save_run_report(
    execution_id: str,
    pipeline_name: str,
    start_time: datetime,
    end_time: datetime,
    status: str,
    results: List[Dict[str, Any]],
) -> str:
    """
    Persiste el reporte de ejecución en S3.
    Devuelve el s3_key del reporte guardado.
    """
    report = {
        "execution_id":   execution_id,
        "pipeline":       pipeline_name,
        "start_time":     start_time.isoformat() + "Z",
        "end_time":       end_time.isoformat() + "Z",
        "duration_s":     round((end_time - start_time).total_seconds(), 2),
        "status":         status,
        "total_sources":  len(results),
        "successful":     sum(1 for r in results if r.get("status") == "success"),
        "skipped":        sum(1 for r in results if r.get("status") == "skipped"),
        "failed":         sum(1 for r in results if r.get("status") in ("error", "partial")),
        "details":        results,
    }

    date_path = start_time.strftime("%Y/%m/%d")
    s3_key    = f"{S3_AUDIT_PREFIX}/{date_path}/run_{pipeline_name}_{execution_id}.json"

    content = json.dumps(report, indent=2, ensure_ascii=False, default=str).encode("utf-8")
    s3 = _get_client()
    s3.put_object(
        Bucket=S3_BUCKET,
        Key=s3_key,
        Body=content,
        ContentType="application/json",
    )

    logger.info("Reporte de ejecución guardado en S3", s3_key=s3_key, status=status)
    return s3_key
