import json

import pytest

from minsa_dist.events import Event, InvalidMessage, payload_schema_for


def test_roundtrip_preserva_el_sobre():
    e = Event(type="silver.completed.his", payload={"step": "silver.his", "status": "completed"},
              source="silver-worker-1", run_id="r1", correlation_id="r1")
    back = Event.from_json(e.to_json())
    assert back == e
    assert back.routing_key == "silver.completed.his"


def test_child_hereda_correlacion_y_causalidad():
    parent = Event(type="bronze.request.sien_his", payload={"step": "bronze.sien_his"},
                   source="api", run_id="r1", correlation_id="r1")
    child = parent.child("bronze.completed.sien_his",
                         {"step": "bronze.sien_his", "status": "completed"}, "ingest-1")
    assert child.run_id == "r1"
    assert child.correlation_id == "r1"
    assert child.causation_id == parent.event_id
    assert child.event_id != parent.event_id


@pytest.mark.parametrize("type_,schema", [
    ("bronze.request.sien_his", "step.request.schema.json"),
    ("gold.completed.star", "step.status.schema.json"),
    ("silver.partition.digemid_detalle", "silver.partition.schema.json"),
    ("pipeline.run.completed", "pipeline.run.schema.json"),
    ("tx.2pc.prepared", "tx.schema.json"),
    ("alert.stock.critical", None),
])
def test_esquema_de_payload_por_tipo(type_, schema):
    assert payload_schema_for(type_) == schema


def test_json_invalido_es_mensaje_envenenado():
    with pytest.raises(InvalidMessage):
        Event.from_json(b"{no es json")


def test_contrato_incumplido_en_el_payload():
    bad = Event(type="gold.request.star", payload={"step": "platinum.star"}, source="x").to_dict()
    with pytest.raises(InvalidMessage, match="Contrato incumplido"):
        Event.from_json(json.dumps(bad).encode())


def test_sobre_sin_campos_obligatorios():
    with pytest.raises(InvalidMessage):
        Event.from_json(json.dumps({"type": "a.b", "payload": {}}).encode())


def test_fail_point_solo_valores_conocidos():
    ok = Event(type="gold.request.star", payload={"step": "gold.star", "fail_point": "after_prepare"},
               source="x")
    Event.from_json(ok.to_json())
    bad = Event(type="gold.request.star", payload={"step": "gold.star", "fail_point": "boom"}, source="x")
    with pytest.raises(InvalidMessage):
        Event.from_json(bad.to_json())
