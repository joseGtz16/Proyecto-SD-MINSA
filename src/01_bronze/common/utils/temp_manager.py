"""
utils/temp_manager.py
Gestión de carpetas temporales compatibles con Windows y Linux.
Limpia antes y después de cada ingesta.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from utils.logger import StructuredLogger

logger = StructuredLogger("TempManager")


def ensure_clean_dir(path: Path) -> Path:
    """
    Crea el directorio si no existe.
    Si ya existe lo limpia completamente (elimina contenido previo).
    """
    if path.exists():
        shutil.rmtree(path)
        logger.info("Temp dir limpiado", path=str(path))
    path.mkdir(parents=True, exist_ok=True)
    logger.info("Temp dir creado", path=str(path))
    return path


def cleanup_dir(path: Path) -> None:
    """Elimina el directorio temporal y todo su contenido."""
    if path.exists():
        shutil.rmtree(path)
        logger.info("Temp dir eliminado", path=str(path))
