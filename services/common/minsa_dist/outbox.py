"""Transactional Outbox + relay.

Problema (escritura dual): si un servicio actualiza su BD y LUEGO publica en el
broker, una caída entre ambos deja el sistema inconsistente (estado cambiado sin
evento, o evento sin estado). Solución: el mensaje se INSERTA en la tabla outbox
dentro de la misma transacción ACID local que el cambio de estado; un relay
independiente lo publica después (at-least-once) y lo marca como publicado.

Varias réplicas pueden correr el relay a la vez: SELECT ... FOR UPDATE SKIP LOCKED
reparte las filas sin que dos relays publiquen la misma.
"""
from __future__ import annotations

import json
import threading
import time

from psycopg2.extras import Json

from .db import connect_catalog
from .events import Event
from .logs import jlog
from .messaging import EXCHANGE_COMMANDS, EXCHANGE_EVENTS, Publisher, _props


def enqueue(cur, event: Event, exchange: str = EXCHANGE_EVENTS) -> None:
    """Encola un mensaje en el outbox usando el cursor de la transacción en curso."""
    cur.execute(
        "INSERT INTO outbox (event_id, exchange, routing_key, body) VALUES (%s, %s, %s, %s)",
        (event.event_id, exchange, event.routing_key, Json(event.to_dict())),
    )


def enqueue_command(cur, event: Event) -> None:
    enqueue(cur, event, EXCHANGE_COMMANDS)


class OutboxRelay(threading.Thread):
    def __init__(self, amqp_url: str, service: str, batch: int = 100, idle_sleep: float = 0.3):
        super().__init__(name="outbox-relay", daemon=True)
        self.publisher = Publisher(amqp_url, f"{service}-outbox")
        self.service, self.batch, self.idle_sleep = service, batch, idle_sleep
        self._stop = threading.Event()
        self.published = 0

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        conn = None
        while not self._stop.is_set():
            try:
                if conn is None or conn.closed:
                    conn = connect_catalog()
                n = self.relay_once(conn)
                if n == 0:
                    time.sleep(self.idle_sleep)
            except Exception as exc:  # noqa: BLE001 — el relay nunca debe morir
                jlog("Fallo en outbox relay; reintentando", source=self.service,
                     level="WARNING", error=str(exc))
                try:
                    if conn is not None:
                        conn.rollback()
                except Exception:  # noqa: BLE001
                    conn = None
                time.sleep(2)

    def relay_once(self, conn) -> int:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, exchange, routing_key, body FROM outbox "
                "WHERE published_at IS NULL ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED",
                (self.batch,))
            rows = cur.fetchall()
            if not rows:
                conn.rollback()
                return 0
            for _id, exchange, routing_key, body in rows:
                data = body if isinstance(body, dict) else json.loads(body)
                event = Event.from_dict(data, validate_contract=False)
                self.publisher.publish(exchange, routing_key, event.to_json(), _props(event))
            cur.execute("UPDATE outbox SET published_at = now() WHERE id = ANY(%s)",
                        ([r[0] for r in rows],))
        conn.commit()
        self.published += len(rows)
        return len(rows)

