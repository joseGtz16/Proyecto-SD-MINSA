"""Sobre de mensajes del sistema (estilo CloudEvents) y validación de contratos.

Todos los mensajes que viajan por el MOM comparten este sobre. Separar sobre y
payload permite que el middleware (RabbitMQ), el gateway WebSocket (Node.js) y
los workers (Python) interoperen sin compartir código: solo comparten el
contrato JSON Schema de contracts/events/ — heterogeneidad resuelta por formato
de intercambio, no por lenguaje.
"""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional

SCHEMA_VERSION = "1.0"

# Prefijo de tipo -> archivo de esquema del payload.
_PAYLOAD_SCHEMAS = {
    "request": "step.request.schema.json",
    "started": "step.status.schema.json",
    "completed": "step.status.schema.json",
    "failed": "step.status.schema.json",
    "skipped": "step.status.schema.json",
    "partition": "silver.partition.schema.json",
}


class InvalidMessage(ValueError):
    """Mensaje que no cumple el contrato: no se reintenta, va directo a la dead-letter."""


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass
class Event:
    type: str
    payload: Dict[str, Any]
    source: str
    run_id: Optional[str] = None
    correlation_id: Optional[str] = None
    causation_id: Optional[str] = None
    event_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    occurred_at: str = field(default_factory=utcnow_iso)
    schema_version: str = SCHEMA_VERSION
    # Datos de ENTREGA del consumidor (intento actual y maximo). No forma parte del mensaje: no se serializa.
    delivery: Dict[str, int] = field(default_factory=lambda: {"attempt": 0, "max": 0}, repr=False, compare=False)

    @property
    def routing_key(self) -> str:
        return self.type

    def child(self, type_: str, payload: Dict[str, Any], source: str) -> "Event":
        """Mensaje causado por éste: hereda run_id y correlation_id (trazabilidad de la saga)."""
        return Event(type=type_, payload=payload, source=source, run_id=self.run_id,
                     correlation_id=self.correlation_id or self.event_id,
                     causation_id=self.event_id)

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data.pop("delivery", None)      # transitorio: nunca viaja en el sobre
        return data

    def to_json(self) -> bytes:
        return json.dumps(self.to_dict(), ensure_ascii=False, default=str).encode("utf-8")

    @classmethod
    def from_dict(cls, data: Dict[str, Any], validate_contract: bool = True) -> "Event":
        if validate_contract:
            validate(data)
        known: Dict[str, Any] = {k: data.get(k) for k in cls.__dataclass_fields__ if k in data and k != "delivery"}
        return cls(**known)

    @classmethod
    def from_json(cls, body: bytes, validate_contract: bool = True) -> "Event":
        try:
            data = json.loads(body)
        except (TypeError, ValueError) as exc:
            raise InvalidMessage(f"JSON inválido: {exc}") from exc
        if not isinstance(data, dict):
            raise InvalidMessage("El mensaje debe ser un objeto JSON")
        return cls.from_dict(data, validate_contract)


def contracts_dir() -> Path:
    """Ubica contracts/ (env CONTRACTS_DIR, o subiendo desde este archivo)."""
    env = os.getenv("CONTRACTS_DIR")
    if env:
        return Path(env)
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "contracts" / "events"
        if candidate.is_dir():
            return parent / "contracts"
    raise FileNotFoundError("No se encontró el directorio contracts/")


@lru_cache(maxsize=None)
def _load_schema(name: str) -> Dict[str, Any]:
    with open(contracts_dir() / "events" / name, encoding="utf-8") as fh:
        return json.load(fh)


def payload_schema_for(type_: str) -> Optional[str]:
    parts = type_.split(".")
    if parts[0] == "pipeline":
        return "pipeline.run.schema.json"
    if parts[0] == "tx":
        return "tx.schema.json"
    if len(parts) >= 2:
        return _PAYLOAD_SCHEMAS.get(parts[1])
    return None


def validate(data: Dict[str, Any]) -> None:
    """Valida sobre + payload. Lanza InvalidMessage si no cumple el contrato."""
    import jsonschema

    try:
        jsonschema.validate(data, _load_schema("envelope.schema.json"))
        schema = payload_schema_for(data["type"])
        if schema:
            jsonschema.validate(data["payload"], _load_schema(schema))
    except jsonschema.ValidationError as exc:
        raise InvalidMessage(f"Contrato incumplido ({data.get('type')}): {exc.message}") from exc
