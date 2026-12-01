"""Lock distribuido (Redis) con token de cercado emitido por una AUTORIDAD externa (PostgreSQL).

En producción la autoridad es `fencing_tokens` del catálogo; aquí se simula con un contador, y el
comportamiento contra PostgreSQL real se prueba en tests/integration/test_fencing.py.
"""
import threading
import time

import fakeredis
import pytest
import redis

from minsa_dist.locks import DistributedLock, LockLost, LockTimeout, distributed_lock


class Autoridad:
    """Imita fencing_tokens: estrictamente creciente por recurso, sin depender del estado de Redis."""

    def __init__(self):
        self._n, self._mutex = {}, threading.Lock()

    def __call__(self, resource: str) -> int:
        with self._mutex:
            self._n[resource] = self._n.get(resource, 0) + 1
            return self._n[resource]


@pytest.fixture()
def r():
    return fakeredis.FakeRedis(decode_responses=True)


@pytest.fixture()
def autoridad():
    return Autoridad()


def esperar(cond, timeout=3.0, paso=0.02):
    fin = time.time() + timeout
    while time.time() < fin:
        if cond():
            return True
        time.sleep(paso)
    return cond()


def test_exclusion_mutua(r, autoridad):
    a = DistributedLock(r, "dw", ttl_ms=5000, owner="a", token_source=autoridad)
    b = DistributedLock(r, "dw", ttl_ms=5000, owner="b", token_source=autoridad)
    a.acquire(timeout_s=1)
    with pytest.raises(LockTimeout):
        b.acquire(timeout_s=0.3, poll_s=0.05)
    a.release()
    b.acquire(timeout_s=1)
    b.release()


def test_no_libera_el_lock_ajeno(r, autoridad):
    a = DistributedLock(r, "dw", ttl_ms=5000, owner="a", token_source=autoridad)
    a.acquire(timeout_s=1)
    intruso = DistributedLock(r, "dw", ttl_ms=5000, owner="intruso", token_source=autoridad)
    assert intruso.release() is False            # el token no coincide
    assert r.get("lock:dw") == a.token
    a.release()


def test_fencing_token_monotono(r, autoridad):
    tokens = []
    for owner in ("a", "b", "c"):
        with distributed_lock("dw", owner, client=r, token_source=autoridad) as lk:
            tokens.append(lk.fencing_token)
    assert tokens == sorted(tokens) and len(set(tokens)) == 3


def test_el_token_no_retrocede_si_redis_pierde_todos_sus_datos(r, autoridad):
    """Con el INCR en Redis, un reinicio sin disco o un failover reiniciaba el contador y el token RETROCEDIA.
    Con PostgreSQL como autoridad el token sigue creciendo y el titular obsoleto se entera de que perdio el lock."""
    a = DistributedLock(r, "dw", ttl_ms=300, owner="a", token_source=autoridad)
    a.acquire(timeout_s=1)

    r.flushall()                                  # Redis pierde TODO: el lock de a desaparece
    b = DistributedLock(r, "dw", ttl_ms=5000, owner="b", token_source=autoridad)
    b.acquire(timeout_s=1)                        # b puede tomarlo: hay DOS titulares "vigentes"

    assert b.fencing_token > a.fencing_token, "el token debe seguir creciendo aunque Redis se vacie"
    assert esperar(a.lost.is_set), "el watchdog de a debe detectar que ya no es el dueño"
    with pytest.raises(LockLost):
        a.check()
    b.release()


def test_si_no_se_puede_emitir_el_token_se_falla_cerrado_y_no_queda_lock_huerfano(r):
    def autoridad_caida(resource):
        raise RuntimeError("catalogo no disponible")

    a = DistributedLock(r, "dw", ttl_ms=5000, owner="a", token_source=autoridad_caida)
    with pytest.raises(RuntimeError, match="catalogo"):
        a.acquire(timeout_s=1)
    assert r.get("lock:dw") is None, "un lock sin token valido no debe quedar tomado"
    assert a.fencing_token is None


def test_lease_expira_si_el_duenio_muere(r, autoridad):
    a = DistributedLock(r, "dw", ttl_ms=200, owner="a", token_source=autoridad)
    a.acquire(timeout_s=1)
    a._stop_renew.set()                           # simula proceso colgado: sin watchdog
    time.sleep(0.4)
    b = DistributedLock(r, "dw", ttl_ms=5000, owner="b", token_source=autoridad)
    b.acquire(timeout_s=1)
    b.release()


def test_watchdog_renueva_mientras_el_duenio_vive(r, autoridad):
    a = DistributedLock(r, "dw", ttl_ms=300, owner="a", token_source=autoridad)
    a.acquire(timeout_s=1)
    time.sleep(0.7)                               # > TTL: sin renovación ya habría expirado
    assert r.get("lock:dw") == a.token
    assert not a.lost.is_set()
    a.release()


class RedisInestable(fakeredis.FakeRedis):
    """Falla `eval` (la renovación) las veces indicadas una vez armado."""

    fallos_restantes = 0
    armado = False

    def eval(self, *args, **kwargs):
        if self.armado and self.fallos_restantes != 0:
            self.fallos_restantes -= 1
            raise redis.ConnectionError("Redis no responde")
        return super().eval(*args, **kwargs)


def test_el_watchdog_sobrevive_a_un_error_transitorio_de_redis(autoridad):
    """Antes, una ConnectionError mataba el hilo del watchdog en silencio y el lock expiraba 30 s despues."""
    cli = RedisInestable(decode_responses=True)
    a = DistributedLock(cli, "dw", ttl_ms=900, owner="a", token_source=autoridad)
    a.acquire(timeout_s=1)
    cli.fallos_restantes, cli.armado = 1, True    # una sola renovacion falla
    time.sleep(1.0)                               # varios ciclos: el siguiente debe renovar
    assert not a.lost.is_set()
    assert cli.get("lock:dw") == a.token
    a.release()


def test_errores_sostenidos_de_redis_marcan_el_lock_como_perdido(autoridad):
    cli = RedisInestable(decode_responses=True)
    a = DistributedLock(cli, "dw", ttl_ms=300, owner="a", token_source=autoridad)
    a.acquire(timeout_s=1)
    cli.fallos_restantes, cli.armado = -1, True   # todas las renovaciones fallan
    assert esperar(a.lost.is_set, timeout=2.0), "tras 2/3 del TTL sin renovar, el dueño debe darse por perdido"
    with pytest.raises(LockLost):
        a.check()


def test_contencion_entre_hilos_secciones_criticas_no_se_solapan(r, autoridad):
    dentro, maximo = [0], [0]
    mutex = threading.Lock()

    def trabajo(i):
        with distributed_lock("sc", f"w{i}", ttl_ms=2000, timeout_s=10, client=r, token_source=autoridad):
            with mutex:
                dentro[0] += 1
                maximo[0] = max(maximo[0], dentro[0])
            time.sleep(0.02)
            with mutex:
                dentro[0] -= 1

    hilos = [threading.Thread(target=trabajo, args=(i,)) for i in range(6)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    assert maximo[0] == 1
