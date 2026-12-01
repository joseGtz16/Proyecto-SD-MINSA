"""Outbox: una fila veneno no bloquea a las demas, pasa a `dead` y se puede recuperar. Contra PostgreSQL REAL."""
from __future__ import annotations

import json
import uuid

import pika
import pytest
from psycopg2.extras import Json

from minsa_dist import outbox
from minsa_dist.events import Event


class PublicadorFalso:
    def __init__(self, error=None):
        self.publicados, self.error = [], error

    def publish(self, exchange, routing_key, body, props):
        if self.error:
            raise self.error
        self.publicados.append((exchange, routing_key, json.loads(body)["event_id"]))


@pytest.fixture()
def relay(catalog_schema, monkeypatch):
    monkeypatch.setattr(outbox, "OUTBOX_MAX_ATTEMPTS", 3)
    r = outbox.OutboxRelay("amqp://no-se-usa", "prueba", publisher=PublicadorFalso())
    yield r
    r.stop()


@pytest.fixture()
def limpio(catalog):
    with catalog.cursor() as cur:
        cur.execute("DELETE FROM outbox WHERE routing_key LIKE 'prueba.%'")
    yield catalog
    with catalog.cursor() as cur:
        cur.execute("DELETE FROM outbox WHERE routing_key LIKE 'prueba.%'")


def _insertar(cat, cuerpo, rk="prueba.evento") -> int:
    with cat.cursor() as cur:
        cur.execute("INSERT INTO outbox (event_id, exchange, routing_key, body) VALUES (%s, 'minsa.events', %s, %s) RETURNING id",
                    (str(uuid.uuid4()), rk, Json(cuerpo)))
        return cur.fetchone()[0]


def _fila(cat, id_):
    with cat.cursor() as cur:
        cur.execute("SELECT published_at IS NOT NULL, attempts, dead_at IS NOT NULL, last_error, resolution FROM outbox WHERE id = %s", (id_,))
        return cur.fetchone()


def _valido(rk="prueba.evento") -> dict:
    return Event(type=rk, payload={"x": 1}, source="prueba").to_dict()


def test_una_fila_veneno_no_bloquea_a_las_demas_y_acaba_dead(relay, limpio, catalog):
    ok1 = _insertar(catalog, _valido())
    veneno = _insertar(catalog, {"esto": "no es un evento"})              # falla SIEMPRE igual al construirse
    ok2 = _insertar(catalog, _valido())

    from minsa_dist import db as mdb
    conn = mdb.connect_catalog()
    try:
        relay.relay_once(conn)                                            # ciclo 1: las validas salen, el veneno cuenta 1 intento
        assert _fila(catalog, ok1)[0] and _fila(catalog, ok2)[0], "el veneno no bloquea a las demas (antes revertia el lote entero)"
        assert _fila(catalog, veneno)[:3] == (False, 1, False)
        relay.relay_once(conn)
        relay.relay_once(conn)                                            # tercer intento: pasa a dead
    finally:
        conn.close()
    publicada, intentos, muerta, error, _ = _fila(catalog, veneno)
    assert (publicada, intentos, muerta) == (False, 3, True) and error
    propios = [x for x in relay.publisher.publicados if x[1] == "prueba.evento"]   # el relay tambien drena filas ajenas
    assert len(propios) == 2


def test_una_fila_dead_ya_no_se_selecciona(relay, limpio, catalog):
    veneno = _insertar(catalog, {"roto": True})
    from minsa_dist import db as mdb
    conn = mdb.connect_catalog()
    try:
        for _ in range(3):
            relay.relay_once(conn)
        assert relay.relay_once(conn) == 0, "la fila dead deja de procesarse (no se reintenta en bucle)"
    finally:
        conn.close()
    assert _fila(catalog, veneno)[2] is True


def test_una_caida_del_broker_NO_cuenta_como_veneno(limpio, catalog_schema, catalog, monkeypatch):
    """Si RabbitMQ cae, el lote se revierte y se reintenta SIN contar intentos: si no, una caida mataria todo en segundos."""
    monkeypatch.setattr(outbox, "OUTBOX_MAX_ATTEMPTS", 1)
    r = outbox.OutboxRelay("amqp://no-se-usa", "prueba", publisher=PublicadorFalso(error=pika.exceptions.AMQPConnectionError("caido")))
    id_ = _insertar(catalog, _valido())
    from minsa_dist import db as mdb
    conn = mdb.connect_catalog()
    try:
        for _ in range(3):
            with pytest.raises(pika.exceptions.AMQPConnectionError):
                r.relay_once(conn)
            conn.rollback()
    finally:
        conn.close()
    publicada, intentos, muerta, _, _ = _fila(catalog, id_)
    assert (publicada, intentos, muerta) == (False, 0, False)


def test_recuperar_una_fila_dead_requeue_y_se_publica(relay, limpio, catalog):
    """Flujo de scripts/outbox_admin.sh requeue: se corrige la causa, se reinician los intentos y sale."""
    id_ = _insertar(catalog, {"roto": True})
    from minsa_dist import db as mdb
    conn = mdb.connect_catalog()
    try:
        for _ in range(3):
            relay.relay_once(conn)
        assert _fila(catalog, id_)[2] is True

        with catalog.cursor() as cur:                                     # "corregir la causa" + requeue
            cur.execute("UPDATE outbox SET body = %s, attempts = 0, dead_at = NULL, last_error = NULL, "
                        "resolution = %s WHERE id = %s AND dead_at IS NOT NULL",
                        (Json(_valido()), "requeued: cuerpo corregido", id_))
        relay.relay_once(conn)
    finally:
        conn.close()
    publicada, _, muerta, _, resolucion = _fila(catalog, id_)
    assert publicada and not muerta and resolucion.startswith("requeued")
