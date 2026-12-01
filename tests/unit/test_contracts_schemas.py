"""Los contratos de eventos (contracts/events/*.json) son JSON Schema validos y consistentes."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts" / "events"
ESQUEMAS = sorted(CONTRACTS.glob("*.schema.json"))


def test_hay_contratos_de_eventos():
    assert ESQUEMAS, "contracts/events/ no tiene esquemas: el sobre y los payloads no se pueden validar"


@pytest.mark.parametrize("path", ESQUEMAS, ids=lambda p: p.name)
def test_es_un_json_schema_valido(path):
    """Un esquema mal formado no falla al cargarse: falla recien al validar el primer mensaje, en caliente."""
    schema = json.loads(path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)


@pytest.mark.parametrize("path", ESQUEMAS, ids=lambda p: p.name)
def test_declara_id_y_titulo(path):
    schema = json.loads(path.read_text(encoding="utf-8"))
    assert schema.get("$id"), f"{path.name}: falta $id"
    assert schema.get("title"), f"{path.name}: falta title"


def test_los_id_son_unicos():
    ids = [json.loads(p.read_text(encoding="utf-8")).get("$id") for p in ESQUEMAS]
    assert len(ids) == len(set(ids)), f"$id duplicados: {sorted(i for i in ids if ids.count(i) > 1)}"


def test_el_sobre_exige_los_campos_de_correlacion():
    """event_id es la clave de idempotencia; run_id/correlation_id/causation_id permiten reconstruir una saga."""
    sobre = json.loads((CONTRACTS / "envelope.schema.json").read_text(encoding="utf-8"))
    assert {"event_id", "type", "source", "occurred_at", "schema_version", "payload"} <= set(sobre["required"])
    assert {"run_id", "correlation_id", "causation_id"} <= set(sobre["properties"])
