"""Semántica de entrega del Consumer: ack, reintento con TTL y dead-letter."""
import pika

from minsa_dist.events import Event
from minsa_dist.messaging import EXCHANGE_DLX, Consumer, PermanentError, QueueSpec


class FakeChannel:
    def __init__(self):
        self.acks, self.published = [], []

    def basic_ack(self, tag):
        self.acks.append(tag)

    def basic_publish(self, exchange, routing_key, body, props):
        self.published.append((exchange, routing_key, props))


class FakeConn:
    def add_callback_threadsafe(self, fn):
        fn()


class Method:
    delivery_tag = 7


def _consumer():
    c = Consumer("amqp://x", "test")
    c._conn = FakeConn()
    return c


def _props(retries=0, reply_to=None):
    return pika.BasicProperties(headers={"x-retries": retries} if retries else {},
                                message_id="m1", reply_to=reply_to, correlation_id="c1")


SPEC = QueueSpec("q.test", [], retry_delay_ms=100, max_retries=2)
BODY = Event(type="silver.request.his", payload={"step": "silver.his"}, source="t").to_json()


def test_exito_hace_ack():
    ch, c = FakeChannel(), _consumer()
    c._work(ch, Method, _props(), BODY, SPEC, lambda e: None)
    assert ch.acks == [7] and ch.published == []


def test_handler_recibe_el_numero_de_intento():
    ch, c, seen = FakeChannel(), _consumer(), {}
    c._work(ch, Method, _props(retries=1), BODY, SPEC, lambda e: seen.update(e.delivery))
    assert seen == {"attempt": 1, "max": 2}


def test_fallo_transitorio_va_a_la_cola_de_reintento():
    ch, c = FakeChannel(), _consumer()

    def boom(e):
        raise ConnectionError("db caída")
    c._work(ch, Method, _props(retries=0), BODY, SPEC, boom)
    exchange, key, props = ch.published[0]
    assert (exchange, key) == ("", "q.test.retry")
    assert props.headers["x-retries"] == 1
    assert ch.acks == [7]


def test_reintentos_agotados_van_a_dead_letter():
    ch, c = FakeChannel(), _consumer()

    def boom(e):
        raise ConnectionError("db caída")
    c._work(ch, Method, _props(retries=2), BODY, SPEC, boom)
    exchange, key, props = ch.published[0]
    assert (exchange, key) == (EXCHANGE_DLX, "q.test")
    assert "reintentos agotados" in props.headers["x-death-reason"]


def test_mensaje_envenenado_va_directo_a_dead_letter():
    ch, c = FakeChannel(), _consumer()
    c._work(ch, Method, _props(), b"{basura", SPEC, lambda e: None)
    assert ch.published[0][0] == EXCHANGE_DLX and ch.acks == [7]


def test_error_permanente_no_se_reintenta():
    ch, c = FakeChannel(), _consumer()

    def perm(e):
        raise PermanentError("sin datos")
    c._work(ch, Method, _props(), BODY, SPEC, perm)
    assert ch.published[0][0] == EXCHANGE_DLX


def test_rpc_publica_respuesta_en_reply_to():
    ch, c = FakeChannel(), _consumer()
    c._work(ch, Method, _props(reply_to="amq.gen-1"), BODY, SPEC, lambda e: {"ok": True})
    exchange, key, props = ch.published[0]
    assert (exchange, key) == ("", "amq.gen-1") and props.correlation_id == "c1"
