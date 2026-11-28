import threading
import time

import fakeredis
import pytest

from minsa_dist.locks import DistributedLock, LockTimeout, distributed_lock


@pytest.fixture()
def r():
    return fakeredis.FakeRedis(decode_responses=True)


def test_exclusion_mutua(r):
    a = DistributedLock(r, "dw", ttl_ms=5000, owner="a")
    b = DistributedLock(r, "dw", ttl_ms=5000, owner="b")
    a.acquire(timeout_s=1)
    with pytest.raises(LockTimeout):
        b.acquire(timeout_s=0.3, poll_s=0.05)
    a.release()
    b.acquire(timeout_s=1)
    b.release()


def test_no_libera_el_lock_ajeno(r):
    a = DistributedLock(r, "dw", ttl_ms=5000, owner="a")
    a.acquire(timeout_s=1)
    intruso = DistributedLock(r, "dw", ttl_ms=5000, owner="intruso")
    assert intruso.release() is False            # el token no coincide
    assert r.get("lock:dw") == a.token
    a.release()


def test_fencing_token_monotono(r):
    tokens = []
    for owner in ("a", "b", "c"):
        with distributed_lock("dw", owner, client=r) as lk:
            tokens.append(lk.fencing_token)
    assert tokens == sorted(tokens) and len(set(tokens)) == 3


def test_lease_expira_si_el_duenio_muere(r):
    a = DistributedLock(r, "dw", ttl_ms=200, owner="a")
    a.acquire(timeout_s=1)
    a._stop_renew.set()                           # simula proceso colgado: sin watchdog
    time.sleep(0.4)
    b = DistributedLock(r, "dw", ttl_ms=5000, owner="b")
    b.acquire(timeout_s=1)
    b.release()


def test_watchdog_renueva_mientras_el_duenio_vive(r):
    a = DistributedLock(r, "dw", ttl_ms=300, owner="a")
    a.acquire(timeout_s=1)
    time.sleep(0.7)                               # > TTL: sin renovación ya habría expirado
    assert r.get("lock:dw") == a.token
    a.release()


def test_contencion_entre_hilos_secciones_criticas_no_se_solapan(r):
    dentro, maximo = [0], [0]
    mutex = threading.Lock()

    def trabajo(i):
        with distributed_lock("sc", f"w{i}", ttl_ms=2000, timeout_s=10, client=r):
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
