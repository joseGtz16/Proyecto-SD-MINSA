"""Middleware Orientado a Mensajes (MOM) sobre RabbitMQ / AMQP 0-9-1.

Topología (declarada de forma idempotente por cada servicio al arrancar):

    minsa.commands  (topic)  comandos punto a punto: <capa>.request.<paso>, silver.partition.*
    minsa.events    (topic)  eventos pub/sub:       <capa>.<estado>.<paso>, pipeline.*, tx.*, alert.*
    minsa.dlx       (topic)  mensajes muertos (dead-letter) -> colas <cola>.dead

Por cada cola de trabajo <q> se declaran:
    <q>        cola durable (competing consumers: N réplicas comparten la carga)
    <q>.retry  cola de espera con TTL; al expirar re-encamina a <q> (reintento con backoff)
    <q>.dead   cola de mensajes envenenados / agotados (inspección manual)

Garantías: entrega at-least-once (ack manual + mensajes persistentes + publisher
confirms). Los consumidores deben ser idempotentes: los pasos del pipeline lo son por su
máquina de estados y su claim con lease (pipeline.claim_step); no existe una tabla de
"mensajes procesados".

Detalle de concurrencia: pika no es thread-safe. El hilo principal es dueño de la
conexión y procesa I/O (incluidos los heartbeats AMQP); cada mensaje se atiende en un
hilo de trabajo y el ack/publish se reprograma al hilo de la conexión con
add_callback_threadsafe(). Así un job de Silver de 10 minutos no tumba la conexión.
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import pika
from pika.exceptions import AMQPConnectionError

from .events import Event, InvalidMessage
from .logs import jlog

EXCHANGE_COMMANDS = "minsa.commands"
EXCHANGE_EVENTS = "minsa.events"
EXCHANGE_DLX = "minsa.dlx"

Binding = Tuple[str, str]          # (exchange, routing_key con comodines * y #)
Handler = Callable[[Event], Optional[dict]]


class PermanentError(Exception):
    """Error no recuperable: el mensaje va directo a la dead-letter, sin reintentos."""


class Deferred(Exception):
    """El trabajo lo tiene OTRO worker con un lease vigente: no es un fallo.

    Se reencola con retraso SIN consumir `x-retries` (los reintentos son para fallos): si no, el duplicado de
    un paso legítimamente largo agotaría sus reintentos y acabaría en la dead-letter. Un contador aparte
    (`x-deferrals`, tope `QueueSpec.max_deferrals`) acota la espera.
    """


@dataclass
class QueueSpec:
    name: str
    bindings: List[Binding]
    retry_delay_ms: int = 5000
    max_retries: int = 3
    max_deferrals: int = 120        # x retry_delay_ms: ~10 min con el retraso por defecto de 5 s


def _params(url: str) -> pika.URLParameters:
    params = pika.URLParameters(url)
    params.heartbeat = 60
    params.blocked_connection_timeout = 300
    return params


def connect(url: str, service: str, attempts: int = 60, delay: float = 2.0) -> pika.BlockingConnection:
    """Conecta con reintentos: el broker puede arrancar después que el servicio (tolerancia a fallos)."""
    last: Optional[Exception] = None
    for i in range(1, attempts + 1):
        try:
            params = _params(url)
            params.client_properties = {"connection_name": service}
            return pika.BlockingConnection(params)
        except AMQPConnectionError as exc:
            last = exc
            jlog("Broker no disponible, reintentando", source=service, intento=i, error=str(exc))
            time.sleep(delay)
    raise RuntimeError(f"No se pudo conectar a RabbitMQ tras {attempts} intentos: {last}")


def declare_exchanges(ch) -> None:
    for ex in (EXCHANGE_COMMANDS, EXCHANGE_EVENTS, EXCHANGE_DLX):
        ch.exchange_declare(exchange=ex, exchange_type="topic", durable=True)


def declare_queue(ch, spec: QueueSpec) -> None:
    ch.queue_declare(queue=spec.name, durable=True)
    for exchange, key in spec.bindings:
        ch.queue_bind(queue=spec.name, exchange=exchange, routing_key=key)
    # Cola de reintento: sin consumidores; el TTL la "devuelve" a la cola original.
    ch.queue_declare(queue=f"{spec.name}.retry", durable=True, arguments={
        "x-message-ttl": spec.retry_delay_ms,
        "x-dead-letter-exchange": "",
        "x-dead-letter-routing-key": spec.name,
    })
    ch.queue_declare(queue=f"{spec.name}.dead", durable=True)
    ch.queue_bind(queue=f"{spec.name}.dead", exchange=EXCHANGE_DLX, routing_key=spec.name)


def _props(event: Event, headers: Optional[dict] = None, **extra) -> pika.BasicProperties:
    return pika.BasicProperties(
        content_type="application/json",
        delivery_mode=pika.DeliveryMode.Persistent,
        message_id=event.event_id,
        correlation_id=extra.pop("correlation_id", None) or event.correlation_id,
        type=event.type,
        timestamp=int(time.time()),
        headers=headers or {},
        **extra,
    )


class Publisher:
    """Publicador con publisher confirms (el broker confirma la persistencia)."""

    def __init__(self, url: str, service: str):
        self.url, self.service = url, service
        self._conn: Optional[pika.BlockingConnection] = None
        self._ch: Any = None
        self._lock = threading.Lock()

    def _channel(self):
        if self._conn is None or self._conn.is_closed or self._ch is None or self._ch.is_closed:
            self._conn = connect(self.url, self.service)
            self._ch = self._conn.channel()
            self._ch.confirm_delivery()
            declare_exchanges(self._ch)
        return self._ch

    def publish(self, exchange: str, routing_key: str, body: bytes, props: pika.BasicProperties) -> None:
        with self._lock:
            for attempt in (1, 2):
                try:
                    self._channel().basic_publish(exchange, routing_key, body, props)
                    return
                except (AMQPConnectionError, pika.exceptions.ChannelClosed,
                        pika.exceptions.StreamLostError):
                    self._conn = None
                    if attempt == 2:
                        raise

    def publish_event(self, event: Event, exchange: str = EXCHANGE_EVENTS) -> None:
        self.publish(exchange, event.routing_key, event.to_json(), _props(event))

    def close(self) -> None:
        if self._conn and self._conn.is_open:
            self._conn.close()


class Consumer:
    """Consumidor de work queues con ack manual, reintentos y dead-letter.

    Uso:
        c = Consumer(url, "silver-worker", prefetch=1)
        c.add(QueueSpec("q.silver", [(EXCHANGE_COMMANDS, "silver.request.*")]), handler)
        c.run()   # bloquea hasta stop()
    """

    def __init__(self, url: str, service: str, prefetch: int = 1):
        self.url, self.service, self.prefetch = url, service, prefetch
        self._specs: List[Tuple[QueueSpec, Handler]] = []
        self._stopping = threading.Event()
        self._conn: Optional[pika.BlockingConnection] = None
        self._ch: Any = None

    def add(self, spec: QueueSpec, handler: Handler) -> "Consumer":
        self._specs.append((spec, handler))
        return self

    def stop(self) -> None:
        self._stopping.set()

    # ── Bucle principal (dueño de la conexión) ────────────────────────────────
    def run(self) -> None:
        while not self._stopping.is_set():
            try:
                self._conn = connect(self.url, self.service)
                self._ch = self._conn.channel()
                declare_exchanges(self._ch)
                # global_qos=True: el límite de mensajes sin ack es por canal (compartido por
                # todas las colas): una réplica procesa como máximo `prefetch` mensajes a la vez.
                self._ch.basic_qos(prefetch_count=self.prefetch, global_qos=True)
                for spec, handler in self._specs:
                    declare_queue(self._ch, spec)
                    self._ch.basic_consume(
                        queue=spec.name,
                        on_message_callback=self._dispatcher(spec, handler))
                jlog("Consumiendo colas", source=self.service,
                     colas=[s.name for s, _ in self._specs], prefetch=self.prefetch)
                while not self._stopping.is_set():
                    self._conn.process_data_events(time_limit=1)
            except (AMQPConnectionError, pika.exceptions.ChannelClosed,
                    pika.exceptions.StreamLostError, pika.exceptions.ConnectionClosed) as exc:
                jlog("Conexión AMQP perdida; reconectando", source=self.service,
                     level="WARNING", error=str(exc))
                time.sleep(2)
        if self._conn and self._conn.is_open:
            self._conn.close()

    def _dispatcher(self, spec: QueueSpec, handler: Handler):
        def on_message(ch, method, props, body):
            t = threading.Thread(target=self._work, name=f"work-{spec.name}",
                                 args=(ch, method, props, body, spec, handler), daemon=True)
            t.start()
        return on_message

    def _threadsafe(self, fn: Callable[[], None]) -> None:
        conn = self._conn
        if conn is None:
            raise RuntimeError("sin conexion AMQP: no se puede programar el ack/publish")
        conn.add_callback_threadsafe(fn)

    # ── Hilo de trabajo ───────────────────────────────────────────────────────
    def _work(self, ch, method, props, body, spec: QueueSpec, handler: Handler) -> None:
        tag = method.delivery_tag
        headers = dict(props.headers or {})
        retries = int(headers.get("x-retries", 0))
        try:
            event = Event.from_json(body)
            event.delivery = {"attempt": retries, "max": spec.max_retries}
            started = time.time()
            reply = handler(event)
            jlog("Mensaje procesado", source=self.service, cola=spec.name, type=event.type,
                 run_id=event.run_id, event_id=event.event_id,
                 duracion_s=round(time.time() - started, 2))
            if props.reply_to and reply is not None:          # RPC: responder al cliente
                resp = event.child(f"{event.type}.reply", reply, self.service)
                rprops = pika.BasicProperties(content_type="application/json",
                                              correlation_id=props.correlation_id)
                self._threadsafe(lambda: ch.basic_publish("", props.reply_to, resp.to_json(), rprops))
            self._threadsafe(lambda: ch.basic_ack(tag))
        except (InvalidMessage, PermanentError) as exc:
            jlog("Mensaje envenenado -> dead-letter", source=self.service, cola=spec.name,
                 level="ERROR", error=str(exc))
            self._dead_letter(ch, tag, body, props, headers, spec, str(exc))
        except Deferred as exc:
            deferrals = int(headers.get("x-deferrals", 0))
            if deferrals >= spec.max_deferrals:
                self._dead_letter(ch, tag, body, props, headers, spec, f"aplazado {deferrals} veces: {exc}")
            else:
                headers["x-deferrals"] = deferrals + 1
                jlog("Trabajo ocupado por otro worker; se reencola con retraso", source=self.service,
                     cola=spec.name, aplazamiento=deferrals + 1, espera_ms=spec.retry_delay_ms, motivo=str(exc))
                dp = pika.BasicProperties(content_type="application/json", delivery_mode=2,
                                          message_id=props.message_id, type=props.type,
                                          correlation_id=props.correlation_id, headers=headers)

                def _defer():
                    ch.basic_publish("", f"{spec.name}.retry", body, dp)
                    ch.basic_ack(tag)
                self._threadsafe(_defer)
        except Exception as exc:  # noqa: BLE001 — cualquier fallo transitorio se reintenta
            if retries < spec.max_retries:
                headers.update({"x-retries": retries + 1, "x-last-error": str(exc)[:500]})
                jlog("Fallo procesando mensaje; reintento programado", source=self.service,
                     cola=spec.name, level="WARNING", intento=retries + 1,
                     espera_ms=spec.retry_delay_ms, error=str(exc))
                rp = pika.BasicProperties(content_type="application/json", delivery_mode=2,
                                          message_id=props.message_id, type=props.type,
                                          correlation_id=props.correlation_id, headers=headers)

                def _retry():
                    ch.basic_publish("", f"{spec.name}.retry", body, rp)
                    ch.basic_ack(tag)
                self._threadsafe(_retry)
            else:
                self._dead_letter(ch, tag, body, props, headers, spec, f"reintentos agotados: {exc}")

    def _dead_letter(self, ch, tag, body, props, headers, spec: QueueSpec, reason: str) -> None:
        headers = {**headers, "x-death-reason": reason[:500], "x-dead-by": self.service}
        dp = pika.BasicProperties(content_type="application/json", delivery_mode=2,
                                  message_id=props.message_id, type=props.type, headers=headers)

        def _dead():
            ch.basic_publish(EXCHANGE_DLX, spec.name, body, dp)
            ch.basic_ack(tag)
        self._threadsafe(_dead)


class RpcClient:
    """Cliente RPC sobre AMQP (request/reply con reply_to + correlation_id).

    Cada llamada abre una conexión corta y una cola exclusiva de respuesta: simple y
    seguro entre hilos (lo usa el api-service desde los hilos de FastAPI).
    """

    def __init__(self, url: str, service: str):
        self.url, self.service = url, service

    def call(self, routing_key: str, payload: dict, timeout: float = 60.0,
             exchange: str = EXCHANGE_COMMANDS) -> dict:
        conn = connect(self.url, f"{self.service}-rpc", attempts=3, delay=1)
        try:
            ch = conn.channel()
            declare_exchanges(ch)
            result = ch.queue_declare(queue="", exclusive=True, auto_delete=True)
            reply_q = result.method.queue
            corr = str(uuid.uuid4())
            response: Dict[str, dict] = {}

            def on_reply(_ch, _m, props, body):
                if props.correlation_id == corr:
                    response["event"] = Event.from_json(body, validate_contract=False).payload

            ch.basic_consume(queue=reply_q, on_message_callback=on_reply, auto_ack=True)
            event = Event(type=routing_key, payload=payload, source=self.service)
            ch.basic_publish(exchange, routing_key, event.to_json(),
                             _props(event, reply_to=reply_q, correlation_id=corr,
                                    expiration=str(int(timeout * 1000))))
            deadline = time.time() + timeout
            while "event" not in response and time.time() < deadline:
                conn.process_data_events(time_limit=0.5)
            if "event" not in response:
                raise TimeoutError(f"RPC {routing_key} sin respuesta en {timeout}s")
            return response["event"]
        finally:
            if conn.is_open:
                conn.close()


def bindings(exchange: str, keys: Iterable[str]) -> List[Binding]:
    return [(exchange, k) for k in keys]
