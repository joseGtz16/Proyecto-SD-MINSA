"""Exclusión mutua distribuida con Redis (lock con lease + token de propiedad).

  adquirir:  SET lock:<nombre> <token> NX PX <ttl>      (atómico: solo uno lo obtiene)
  renovar:   watchdog extiende el TTL mientras el dueño siga vivo
  liberar:   script Lua "si el valor es MI token, bórralo" (no libera el lock ajeno)

El TTL (lease) garantiza progreso: si el dueño muere, el lock expira y otra réplica
continúa. Limitación conocida (Kleppmann): una pausa larga del proceso (GC, swap)
puede hacer que dos clientes crean tener el lock; por eso cada adquisición devuelve
un token de cercado (fencing token) monótono vía INCR que el recurso protegido puede
verificar. Aquí se registra en los logs/eventos para la demostración.
"""
from __future__ import annotations

import os
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Iterator, Optional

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


def redis_client() -> "redis.Redis":
    return redis.Redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"), decode_responses=True)


class LockTimeout(TimeoutError):
    pass


class DistributedLock:
    def __init__(self, client: "redis.Redis", name: str, ttl_ms: int = 30000, owner: str = ""):
        self.client, self.name, self.ttl_ms = client, f"lock:{name}", ttl_ms
        self.owner = owner
        self.token = f"{owner}:{uuid.uuid4()}"
        self.fencing_token: Optional[int] = None
        self._watchdog: Optional[threading.Thread] = None
        self._held = threading.Event()

    def acquire(self, timeout_s: float = 600, poll_s: float = 0.5) -> int:
        deadline = time.time() + timeout_s
        waited = False
        while True:
            if self.client.set(self.name, self.token, nx=True, px=self.ttl_ms):
                self.fencing_token = int(self.client.incr(f"{self.name}:fence"))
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

    def _start_watchdog(self) -> None:
        def renew():
            interval = self.ttl_ms / 3000.0
            while self._held.wait(0) and not self._stop_renew.wait(interval):
                if not self.client.eval(_EXTEND, 1, self.name, self.token, self.ttl_ms):
                    jlog("Lock perdido (expiró antes de renovar)", source=self.owner,
                         level="ERROR", lock=self.name)
                    return
        self._stop_renew = threading.Event()
        self._watchdog = threading.Thread(target=renew, name=f"watchdog-{self.name}", daemon=True)
        self._watchdog.start()

    def release(self) -> bool:
        self._held.clear()
        if getattr(self, "_stop_renew", None):
            self._stop_renew.set()
        ok = bool(self.client.eval(_RELEASE, 1, self.name, self.token))
        jlog("Lock distribuido liberado", source=self.owner, lock=self.name, ok=ok,
             fencing_token=self.fencing_token)
        return ok


@contextmanager
def distributed_lock(name: str, owner: str, ttl_ms: int = 30000, timeout_s: float = 1800,
                     client: Optional["redis.Redis"] = None) -> Iterator[DistributedLock]:
    lock = DistributedLock(client or redis_client(), name, ttl_ms, owner)
    lock.acquire(timeout_s)
    try:
        yield lock
    finally:
        lock.release()
