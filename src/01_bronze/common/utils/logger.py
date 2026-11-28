"""
utils/logger.py
Logger JSON estructurado — compatible con CloudWatch y cualquier
agregador de logs (Datadog, ELK, etc.).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime


class StructuredLogger:
    """Emite cada línea de log como JSON puro para facilitar su ingesta."""

    def __init__(self, name: str, level: str = "INFO"):
        self.logger = logging.getLogger(name)
        self.logger.setLevel(getattr(logging, level.upper(), logging.INFO))

        if not self.logger.handlers:
            handler = logging.StreamHandler()
            handler.setFormatter(logging.Formatter("%(message)s"))
            self.logger.addHandler(handler)

    def _emit(self, level: str, message: str, **kwargs) -> None:
        entry = {
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "level":     level,
            "message":   message,
            **kwargs,
        }
        line = json.dumps(entry, ensure_ascii=False, default=str)
        getattr(self.logger, level.lower(), self.logger.info)(line)

    def info(self, message: str, **kwargs):
        self._emit("INFO", message, **kwargs)

    def warning(self, message: str, **kwargs):
        self._emit("WARNING", message, **kwargs)

    def error(self, message: str, **kwargs):
        self._emit("ERROR", message, **kwargs)

    def debug(self, message: str, **kwargs):
        self._emit("DEBUG", message, **kwargs)
