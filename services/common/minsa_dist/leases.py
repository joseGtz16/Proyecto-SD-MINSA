"""Propiedad de los pasos del pipeline: lease + latido (heartbeat) + token de cercado por paso.

Problema que resuelve: antes, `running -> running` se aceptaba sin comprobar dueño, así que dos workers podían
ejecutar y completar el mismo paso (re-entrega de RabbitMQ, caída del outbox entre publicar y confirmar, una
conexión AMQP que cae con el hilo aún trabajando...). Y no había forma de recuperar un paso cuyo worker murió.

Diseño (decisiones en docs/AUDITORIA_TECNICA.md):

  * Quien RECLAMA un paso (pipeline.claim_step) recibe un `owner_token` y un `fence` (+1 en cada reclamo).
  * Toda escritura de estado del paso (completar/fallar) exige coincidir con ambos: un worker que perdió el paso
    no puede escribir aunque siga vivo y crea seguir siendo el dueño.
  * El lease vive en OTRA tabla (`step_leases`) para que una transacción 2PC preparada (in-doubt), que retiene
    bloqueos sobre la fila de `pipeline_steps`, no bloquee el latido y haga caducar el lease de un worker vivo.
  * El latido corre en UN hilo por proceso con UNA conexión dedicada en autocommit, con `lock_timeout` y
    `statement_timeout` cortos: nunca comparte conexión ni transacción con el trabajo del worker.
  * El reloj es siempre el `now()` de PostgreSQL (una sola fuente de tiempo; sin sesgo entre workers).
  * El mero VENCIMIENTO del lease no revoca la propiedad: solo la revoca un takeover (otro worker reclama el
    paso) o el reaper. Un worker lento pero vivo sigue renovando y no es expulsado.
  * Si el proceso no logra renovar durante LEASE/2 se AUTO-CERCA (`lost`): deja de operar en vez de seguir
    escribiendo sin poder demostrar que es el dueño.
"""
from __future__ import annotations

import contextvars
import os
import threading
import time
from dataclasses import dataclass, field

import psycopg2

from .db import catalog_dsn
from .logs import jlog

LEASE_S = float(os.getenv("STEP_LEASE_S", "60"))
HEARTBEAT_S = float(os.getenv("STEP_HEARTBEAT_S", str(LEASE_S / 3)))
FANOUT_LEASE_S = float(os.getenv("STEP_FANOUT_LEASE_S", "1800"))     # paso colectivo (scatter-gather): sin progreso en 30 min
NIL_OWNER = "00000000-0000-0000-0000-000000000000"                   # dueño del lease de un paso COLECTIVO traspasado


class LeaseLost(RuntimeError):
    """El worker ya no es el dueño del paso: debe descartar su resultado y no producir ningún efecto."""


@dataclass(eq=False)
class StepContext:
    run_id: str
    step: str
    worker: str
    owner_token: str
    fence: int
    lost: threading.Event = field(default_factory=threading.Event)
    claimed_at: float = field(default_factory=time.monotonic)

    def ensure_owner(self) -> None:
        """Comprobación FRESCA de propiedad. Llamar justo antes de un efecto que no se puede cercar
        (promover un artefacto en S3, enviar un correo, llamar a una API externa). Lanza LeaseLost."""
        get_keeper().verify(self)

    def check(self) -> None:
        """Comprobación local y barata (sin ir a la BD): úsese entre las fases de un trabajo largo."""
        if self.lost.is_set():
            raise LeaseLost(f"{self.step}: el worker perdió el paso (run {self.run_id})")


_current: contextvars.ContextVar[StepContext | None] = contextvars.ContextVar("minsa_step_context", default=None)


def current_step() -> StepContext | None:
    """Contexto del paso que ejecuta ESTE hilo (lo fija execute_step)."""
    return _current.get()


def set_current(ctx: StepContext | None) -> contextvars.Token:
    return _current.set(ctx)


def reset_current(token: contextvars.Token) -> None:
    _current.reset(token)


def _connect_heartbeat():
    conn = psycopg2.connect(
        catalog_dsn(), connect_timeout=5,
        keepalives=1, keepalives_idle=10, keepalives_interval=5, keepalives_count=3,
        options="-c lock_timeout=2000 -c statement_timeout=5000")
    conn.autocommit = True
    return conn


class LeaseKeeper(threading.Thread):
    def __init__(self, lease_s: float = LEASE_S, heartbeat_s: float = HEARTBEAT_S, connect=None, clock=time.monotonic):
        super().__init__(name="lease-keeper", daemon=True)
        self.lease_s, self.heartbeat_s, self.clock = lease_s, heartbeat_s, clock
        self._connect = connect or _connect_heartbeat
        self._active: dict[tuple[str, str], StepContext] = {}
        self._last_ok: dict[tuple[str, str], float] = {}
        self._mutex = threading.Lock()          # protege _active/_last_ok
        self._db_mutex = threading.Lock()       # serializa el uso de la conexión dedicada
        self._conn = None
        self._stop_evt = threading.Event()      # NO llamarlo _stop: pisaría Thread._stop (TypeError latente en join/is_alive)
        self.lost_total = 0

    # ── registro ──
    def register(self, ctx: StepContext) -> None:
        with self._mutex:
            self._active[(ctx.run_id, ctx.step)] = ctx
            self._last_ok[(ctx.run_id, ctx.step)] = self.clock()

    def unregister(self, ctx: StepContext) -> None:
        with self._mutex:
            self._active.pop((ctx.run_id, ctx.step), None)
            self._last_ok.pop((ctx.run_id, ctx.step), None)

    def active(self) -> list[StepContext]:
        with self._mutex:
            return list(self._active.values())

    def stop(self) -> None:
        self._stop_evt.set()

    # ── hilo de latido ──
    def run(self) -> None:
        while not self._stop_evt.wait(self.heartbeat_s):
            self.renew_all()

    def renew_all(self) -> None:
        for ctx in self.active():
            self._renew(ctx)

    def _conn_or_open(self):
        if self._conn is None or self._conn.closed:
            self._conn = self._connect()
        return self._conn

    def _drop_conn(self) -> None:
        try:
            if self._conn is not None:
                self._conn.close()
        except Exception:  # noqa: BLE001 -- cerrando una conexion ya rota: no hay nada que hacer con el error
            pass
        self._conn = None

    def _renew(self, ctx: StepContext) -> None:
        key = (ctx.run_id, ctx.step)
        try:
            with self._db_mutex:
                conn = self._conn_or_open()
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE step_leases SET heartbeat_at = now(), "
                        "lease_expires_at = now() + make_interval(secs => %s) "
                        "WHERE run_id = %s AND step = %s AND owner_token = %s",
                        (self.lease_s, ctx.run_id, ctx.step, ctx.owner_token))
                    renovado = cur.rowcount == 1
        except Exception as exc:  # noqa: BLE001 -- cualquier fallo de BD: se reintenta o se auto-cerca, nunca se propaga
            with self._db_mutex:
                self._drop_conn()
            sin_renovar = self.clock() - self._last_ok.get(key, ctx.claimed_at)
            if sin_renovar > self.lease_s / 2:
                self._mark_lost(ctx, f"{sin_renovar:.0f}s sin renovar el lease ({type(exc).__name__}): se auto-cerca")
            else:
                jlog("Fallo renovando el lease; se reintenta", level="WARNING", run_id=ctx.run_id, step=ctx.step, error=str(exc))
            return
        if renovado:
            with self._mutex:
                self._last_ok[key] = self.clock()
        else:
            self._mark_lost(ctx, "el paso fue reclamado por otro worker o recuperado por el reaper")

    def _mark_lost(self, ctx: StepContext, motivo: str) -> None:
        ctx.lost.set()
        self.lost_total += 1
        self.unregister(ctx)
        jlog("Lease perdido", level="ERROR", run_id=ctx.run_id, step=ctx.step, worker=ctx.worker,
             fence=ctx.fence, motivo=motivo)

    # ── comprobación fresca (la usa StepContext.ensure_owner) ──
    def verify(self, ctx: StepContext) -> None:
        ctx.check()
        try:
            with self._db_mutex:
                conn = self._conn_or_open()
                with conn.cursor() as cur:
                    cur.execute("SELECT owner_token::text, fence FROM step_leases WHERE run_id = %s AND step = %s",
                                (ctx.run_id, ctx.step))
                    row = cur.fetchone()
        except Exception as exc:  # noqa: BLE001 -- si no se puede verificar se FALLA CERRADO
            with self._db_mutex:
                self._drop_conn()
            raise LeaseLost(f"{ctx.step}: no se pudo verificar la propiedad ({type(exc).__name__})") from exc
        if row is None or row[0] != ctx.owner_token or int(row[1]) != ctx.fence:
            self._mark_lost(ctx, "la propiedad ya no coincide con la del lease")
            raise LeaseLost(f"{ctx.step}: la propiedad ya no coincide (run {ctx.run_id})")


_keeper: LeaseKeeper | None = None
_keeper_mutex = threading.Lock()


def get_keeper() -> LeaseKeeper:
    """Un LeaseKeeper por proceso, creado y arrancado en el primer uso."""
    global _keeper
    with _keeper_mutex:
        if _keeper is None or not _keeper.is_alive():
            _keeper = LeaseKeeper()
            _keeper.start()
        return _keeper
