"""Exclusión mutua distribuida con Redis + token de cercado emitido por PostgreSQL.

  adquirir:  SET lock:<nombre> <token> NX PX <ttl>      (atómico: solo uno lo obtiene)
  renovar:   watchdog extiende el TTL mientras el dueño siga vivo
  liberar:   script Lua "si el valor es MI token, bórralo" (no libera el lock ajeno)

El TTL (lease) garantiza progreso: si el dueño muere, el lock expira y otra réplica continúa.

Limitación conocida (Kleppmann): una pausa larga del proceso (GC, swap) o un Redis que pierde datos puede
hacer que DOS clientes crean tener el lock. Por eso la CORRECCIÓN no depende de Redis:

  * Redis solo da exclusión mutua de EFICIENCIA (evita trabajo duplicado en el caso normal).
  * El token de cercado lo emite PostgreSQL (tabla fencing_tokens del catálogo): es durable (WAL) y
    estrictamente creciente, y NO retrocede si Redis se reinicia, hace failover o pierde sus datos.
  * El RECURSO protegido (el DWH) valida el token dentro de la misma transacción que escribe
    (ver fencing.assert_fence): el titular obsoleto es rechazado aunque siga vivo.

Si el watchdog no logra renovar el lock, lo marca como PERDIDO (`lost`): el dueño debe dejar de operar
(`check()`), en lugar de seguir escribiendo sin exclusión mutua.
"""
from __future__ import annotations

import os
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import redis

from .logs import jlog

_RELEASE = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
else
    return 0
end
"""
_EXTEND = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('pexpire', KEYS[1], ARGV[2])
else
    return 0
end
"""

TokenSource = Callable[[str], int]


def redis_client() -> redis.Redis:
    """Cliente con timeouts: un Redis colgado (no solo caído) no debe bloquear un hilo indefinidamente."""
    return redis.Redis.from_url(
        os.getenv("REDIS_URL", "redis://redis:6379/0"), decode_responses=True,
        socket_timeout=float(os.getenv("REDIS_SOCKET_TIMEOUT_S", "5")),
        socket_connect_timeout=float(os.getenv("REDIS_CONNECT_TIMEOUT_S", "5")),
        health_check_interval=30)


def issue_fencing_token(resource: str) -> int:
    """Emite el siguiente token de cercado del recurso. PostgreSQL es la AUTORIDAD.

    Una sola sentencia atómica: la clave primaria arbitra la creación inicial (sin carrera de
    "comprobar y luego insertar") y el UPDATE incrementa bajo el bloqueo de fila. Va en su propia
    transacción corta (autocommit): el token queda durable ANTES de que alguien lo use.
    """
    from .db import connect_catalog          # import perezoso: locks.py no exige BD para los tests con Redis falso
    conn = connect_catalog(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO fencing_tokens (resource, token) VALUES (%s, 1) "
                "ON CONFLICT (resource) DO UPDATE SET token = fencing_tokens.token + 1 RETURNING token",
                (resource,))
            return int(cur.fetchone()[0])
    finally:
        conn.close()


class LockTimeout(TimeoutError):
    pass


class LockLost(RuntimeError):
    """El lock expiró o no se pudo renovar: quien lo tenía debe dejar de operar sobre el recurso."""


class DistributedLock:
    def __init__(self, client: redis.Redis, name: str, ttl_ms: int = 30000, owner: str = "",
                 token_source: TokenSource | None = None):
        self.client, self.resource, self.ttl_ms = client, name, ttl_ms
        self.name = f"lock:{name}"
        self.owner = owner
        self.token = f"{owner}:{uuid.uuid4()}"
        self._token_source = token_source or issue_fencing_token
        self.fencing_token: int | None = None
        self.lost = threading.Event()
        self._watchdog: threading.Thread | None = None
        self._held = threading.Event()
        self._stop_renew = threading.Event()

    def acquire(self, timeout_s: float = 600, poll_s: float = 0.5) -> int:
        deadline = time.time() + timeout_s
        waited = False
        while True:
            if self.client.set(self.name, self.token, nx=True, px=self.ttl_ms):
                try:
                    # Token de PostgreSQL, emitido DESPUÉS de ganar el lock. Si no se puede emitir, se falla
                    # cerrado: sin token no hay forma de que el recurso rechace a un titular obsoleto.
                    self.fencing_token = int(self._token_source(self.resource))
                except Exception:
                    self.client.eval(_RELEASE, 1, self.name, self.token)
                    raise
                self._held.set()
                self._start_watchdog()
                jlog("Lock distribuido adquirido", source=self.owner, lock=self.name,
                     fencing_token=self.fencing_token, espero=waited)
                return self.fencing_token
            if not waited:
                jlog("Lock ocupado; esperando", source=self.owner, lock=self.name,
                     dueño=self.client.get(self.name))
                waited = True
            if time.time() > deadline:
                raise LockTimeout(f"No se obtuvo {self.name} en {timeout_s}s")
            time.sleep(poll_s)

    def check(self) -> None:
        """Lanza LockLost si el lock se perdió. Llamar entre las fases de un trabajo largo."""
        if self.lost.is_set():
            raise LockLost(f"{self.name} perdido: el dueño debe dejar de operar")

    def _start_watchdog(self) -> None:
        interval = self.ttl_ms / 3000.0

        def renew() -> None:
            last_ok = time.monotonic()
            while self._held.is_set() and not self._stop_renew.wait(interval):
                try:
                    if not self.client.eval(_EXTEND, 1, self.name, self.token, str(self.ttl_ms)):
                        self._mark_lost("expiró o fue tomado por otro")
                        return
                    last_ok = time.monotonic()
                except redis.RedisError as exc:
                    # Error transitorio (Redis reiniciando, red): se reintenta en el siguiente ciclo. Solo se
                    # declara PERDIDO si lleva sin renovarse 2/3 del TTL: pasado eso otro cliente puede haberlo
                    # tomado y seguir operando sería violar la exclusión mutua.
                    if time.monotonic() - last_ok > self.ttl_ms * 2 / 3000.0:
                        self._mark_lost(f"sin poder renovar ({type(exc).__name__})")
                        return
                    jlog("Fallo renovando lock; se reintenta", source=self.owner, level="WARNING",
                         lock=self.name, error=str(exc))

        self._watchdog = threading.Thread(target=renew, name=f"watchdog-{self.name}", daemon=True)
        self._watchdog.start()

    def _mark_lost(self, motivo: str) -> None:
        self.lost.set()
        jlog("Lock perdido", source=self.owner, level="ERROR", lock=self.name, motivo=motivo,
             fencing_token=self.fencing_token)

    def release(self) -> bool:
        self._held.clear()
        self._stop_renew.set()
        try:
            ok = bool(self.client.eval(_RELEASE, 1, self.name, self.token))
        except redis.RedisError as exc:
            jlog("No se pudo liberar el lock (expirará por TTL)", source=self.owner, level="WARNING",
                 lock=self.name, error=str(exc))
            ok = False
        jlog("Lock distribuido liberado", source=self.owner, lock=self.name, ok=ok,
             fencing_token=self.fencing_token)
        return ok


@contextmanager
def distributed_lock(name: str, owner: str, ttl_ms: int = 30000, timeout_s: float = 1800,
                     client: redis.Redis | None = None, token_source: TokenSource | None = None) -> Iterator[DistributedLock]:
    lock = DistributedLock(client or redis_client(), name, ttl_ms, owner, token_source)
    lock.acquire(timeout_s)
    try:
        yield lock
    finally:
        lock.release()
