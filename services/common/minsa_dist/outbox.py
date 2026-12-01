"""Transactional Outbox + relay.

Problema (escritura dual): si un servicio actualiza su BD y LUEGO publica en el
broker, una caída entre ambos deja el sistema inconsistente (estado cambiado sin
evento, o evento sin estado). Solución: el mensaje se INSERTA en la tabla outbox
dentro de la misma transacción ACID local que el cambio de estado; un relay
independiente lo publica después (at-least-once) y lo marca como publicado.

Varias réplicas pueden correr el relay a la vez: SELECT ... FOR UPDATE SKIP LOCKED
reparte las filas sin que dos relays publiquen la misma.

Filas "veneno": una fila que NO se puede construir (JSON inválido, contrato roto) falla siempre igual. Antes
revertía el lote entero en bucle y ningún evento posterior se publicaba. Ahora se cuenta el intento en la
fila y, al llegar a OUTBOX_MAX_ATTEMPTS, pasa a `dead` (con `last_error`) y deja de bloquear a las demás.
Un fallo del BROKER (RabbitMQ caído) no es veneno: el lote se revierte y se reintenta sin contar intentos
(si no, una caída de RabbitMQ mataría todas las filas en segundos).
Recuperación manual de las `dead`: scripts/outbox_admin.sh list|requeue|discard.
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable

from psycopg2.extras import Json

from .db import connect_catalog
from .events import Event
from .logs import jlog
from .messaging import EXCHANGE_COMMANDS, EXCHANGE_EVENTS, Publisher, _props

OUTBOX_MAX_ATTEMPTS = int(os.getenv("OUTBOX_MAX_ATTEMPTS", "5"))
OUTBOX_PURGE_DAYS = int(os.getenv("OUTBOX_PURGE_DAYS", "7"))
HOUSEKEEPING_INTERVAL_S = float(os.getenv("OUTBOX_HOUSEKEEPING_S", "30"))


def enqueue(cur, event: Event, exchange: str = EXCHANGE_EVENTS) -> None:
    """Encola un mensaje en el outbox usando el cursor de la transacción en curso."""
    cur.execute(
        "INSERT INTO outbox (event_id, exchange, routing_key, body) VALUES (%s, %s, %s, %s)",
        (event.event_id, exchange, event.routing_key, Json(event.to_dict())),
    )


def enqueue_command(cur, event: Event) -> None:
    enqueue(cur, event, EXCHANGE_COMMANDS)


class OutboxRelay(threading.Thread):
    def __init__(self, amqp_url: str, service: str, batch: int = 100, idle_sleep: float = 0.3,
                 on_tick: Callable[[], None] | None = None, publisher=None):
        super().__init__(name="outbox-relay", daemon=True)
        self.publisher = publisher or Publisher(amqp_url, f"{service}-outbox")
        self.service, self.batch, self.idle_sleep = service, batch, idle_sleep
        self.on_tick = on_tick                   # tarea periódica (p. ej. el reaper de pasos abandonados)
        self._stop_evt = threading.Event()       # NO llamarlo _stop: pisaría Thread._stop (TypeError latente en join/is_alive)
        self._last_housekeeping = 0.0
        self.published = 0
        self.dead_total = 0

    def stop(self) -> None:
        self._stop_evt.set()

    def run(self) -> None:
        conn = None
        while not self._stop_evt.is_set():
            try:
                if conn is None or conn.closed:
                    conn = connect_catalog()
                n = self.relay_once(conn)
                self._housekeeping_si_toca(conn)
                if n == 0:
                    time.sleep(self.idle_sleep)
            except Exception as exc:  # noqa: BLE001 -- el relay nunca debe morir
                jlog("Fallo en outbox relay; reintentando", source=self.service,
                     level="WARNING", error=str(exc))
                try:
                    if conn is not None:
                        conn.rollback()
                except Exception:  # noqa: BLE001 -- conexion ya rota: se abre otra
                    conn = None
                time.sleep(2)

    def relay_once(self, conn) -> int:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, exchange, routing_key, body FROM outbox "
                "WHERE published_at IS NULL AND dead_at IS NULL ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED",
                (self.batch,))
            rows = cur.fetchall()
            if not rows:
                conn.rollback()
                return 0
            publicadas: list[int] = []
            envenenadas: list[tuple[int, str]] = []
            for id_, exchange, routing_key, body in rows:
                try:
                    data = body if isinstance(body, dict) else json.loads(body)
                    event = Event.from_dict(data, validate_contract=False)
                    payload, props = event.to_json(), _props(event)
                except (ValueError, TypeError, KeyError) as exc:
                    envenenadas.append((id_, f"{type(exc).__name__}: {exc}"))     # fila veneno: no es culpa del broker
                    continue
                # Un error del broker se PROPAGA: el lote se revierte y se reintenta sin contar intentos.
                self.publisher.publish(exchange, routing_key, payload, props)
                publicadas.append(id_)
            if publicadas:
                cur.execute("UPDATE outbox SET published_at = now() WHERE id = ANY(%s)", (publicadas,))
            for id_, error in envenenadas:
                cur.execute(
                    "UPDATE outbox SET attempts = attempts + 1, last_error = %s, "
                    "dead_at = CASE WHEN attempts + 1 >= %s THEN now() ELSE NULL END "
                    "WHERE id = %s RETURNING dead_at IS NOT NULL", (error[:1000], OUTBOX_MAX_ATTEMPTS, id_))
                if cur.fetchone()[0]:
                    self.dead_total += 1
                    jlog("Fila del outbox marcada como DEAD: no se publicará hasta que alguien la recupere",
                         source=self.service, level="ERROR", outbox_id=id_, error=error[:300],
                         accion="scripts/outbox_admin.sh list|requeue|discard")
        conn.commit()
        self.published += len(publicadas)
        return len(rows)

    # ── Mantenimiento periódico ──
    def _housekeeping_si_toca(self, conn) -> None:
        ahora = time.monotonic()
        if ahora - self._last_housekeeping < HOUSEKEEPING_INTERVAL_S:
            return
        self._last_housekeeping = ahora
        try:
            with conn.cursor() as cur:
                # Purga de filas ya publicadas: sin esto la tabla crece sin límite.
                cur.execute("DELETE FROM outbox WHERE id IN (SELECT id FROM outbox WHERE published_at IS NOT NULL "
                            "AND published_at < now() - make_interval(days => %s) LIMIT 1000)", (OUTBOX_PURGE_DAYS,))
                cur.execute("SELECT count(*) FROM outbox WHERE dead_at IS NOT NULL AND resolution IS NULL")
                muertas = cur.fetchone()[0]
            conn.commit()
            if muertas:
                jlog("Hay filas DEAD en el outbox sin resolver", source=self.service, level="WARNING", pendientes=muertas)
        except Exception as exc:  # noqa: BLE001 -- el mantenimiento nunca debe tumbar la publicacion
            conn.rollback()
            jlog("Fallo en el mantenimiento del outbox", source=self.service, level="WARNING", error=str(exc))
        if self.on_tick is not None:
            try:
                self.on_tick()
            except Exception as exc:  # noqa: BLE001 -- idem para la tarea periodica (reaper)
                jlog("Fallo en la tarea periódica del relay", source=self.service, level="WARNING", error=str(exc))
