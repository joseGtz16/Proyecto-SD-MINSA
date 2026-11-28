"""Logging estructurado JSON (una línea por evento), igual al jlog() de src/.

Con N réplicas de cada servicio los logs se intercalan; incluir instancia y run_id
en cada línea permite reconstruir la traza distribuida de una corrida.
"""
from __future__ import annotations

import json
import os
import socket
from datetime import datetime, timezone

INSTANCE = os.getenv("INSTANCE_ID") or socket.gethostname()


def jlog(message: str, source: str = "", level: str = "INFO", **kw) -> None:
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "level": level,
        "source": source or os.getenv("SERVICE_NAME", "minsa"),
        "instance": INSTANCE,
        "message": message,
        **kw,
    }
    print(json.dumps(entry, ensure_ascii=False, default=str), flush=True)
