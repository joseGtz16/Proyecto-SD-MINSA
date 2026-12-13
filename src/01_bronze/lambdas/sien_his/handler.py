"""
AWS Lambda handler — Bronze MINSA / fuente SIEN-HIS
=============================================================================
Envuelve la lógica de ingesta EXISTENTE (common/sources/sien_his_source.run), preservada
verbatim. El handler solo aporta la "plomería" serverless:

  1. Lee el state INDIVIDUAL de esta fuente desde S3 (H9: bronze/_state/sien_his.json).
  2. Ejecuta sien_his_source.run(state)  ← lógica de negocio sin cambios.
  3. Mezcla el patch y persiste el state individual.
  4. Guarda el reporte de auditoría en S3 (bronze/_audit/...).
  5. Devuelve el summary (visible en CloudWatch Logs / respuesta de la invocación).

Empaquetado: deploy_lambdas.sh aplana el contenido de common/ en la raíz del
ZIP, junto a este handler, de modo que 'from sources import ...',
'from storage.s3_client import ...', etc. resuelvan igual que en local.

Runtime: Python 3.11 (Lambda sí soporta 3.11; ver README §Glue Python 3.9).
Handler: handler.lambda_handler
"""
from __future__ import annotations

import os
import sys
from datetime import datetime

# Resolución de imports en Lambda (common aplanado en la raíz) y en local (../../common)
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "common"))

from sources import sien_his_source            # noqa: E402  (lógica de negocio verbatim)
from storage.s3_client import read_state, write_state  # noqa: E402
from audit.audit_logger import save_run_report          # noqa: E402
from utils.logger import StructuredLogger                # noqa: E402

logger = StructuredLogger("Lambda-SIEN-HIS")
SOURCE_KEY = "sien_his"
PIPELINE_NAME = "bronze_sien_his"


def lambda_handler(event, context):
    execution_id = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    start_time = datetime.utcnow()
    logger.info("INICIO Lambda Bronze", source=SOURCE_KEY, execution_id=execution_id)

    # H9: state aislado por fuente -> se envuelve bajo su clave para que run() lo lea igual
    source_state = read_state(SOURCE_KEY)
    state = {SOURCE_KEY: source_state}

    try:
        result, patch = sien_his_source.run(state)
        status = result.get("status", "unknown")
        if patch:
            write_state(SOURCE_KEY, {**source_state, **patch})
    except Exception as exc:  # noqa: BLE001
        logger.error("Error en fuente", source=SOURCE_KEY, error=str(exc))
        result = {"source": SOURCE_KEY, "status": "error", "error": str(exc)}
        status = "error"

    end_time = datetime.utcnow()
    audit_key = save_run_report(
        execution_id=execution_id,
        pipeline_name=PIPELINE_NAME,
        start_time=start_time,
        end_time=end_time,
        status=status,
        results=[result],
    )

    summary = {
        "source": SOURCE_KEY,
        "status": status,
        "execution_id": execution_id,
        "duration_s": round((end_time - start_time).total_seconds(), 2),
        "audit_s3_key": audit_key,
        "result": result,
    }
    logger.info("FIN Lambda Bronze", **{k: summary[k] for k in ("source", "status", "duration_s")})

    # Si la fuente falló, lanzar excepción para que Airflow/Lambda marquen el intento como fallido
    if status in ("error", "partial"):
        raise RuntimeError(f"Ingesta {SOURCE_KEY} falló: {result.get('error') or result.get('errors')}")

    return summary
