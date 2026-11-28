import threading

from minsa_dist.service import Service


class FakeRegistry:
    """Consul simulado: falla las primeras `down` llamadas (aún no arrancó)."""

    enabled = True

    def __init__(self, down: int):
        self.down, self.calls, self.deregistered = down, 0, False
        self.ok = threading.Event()

    def register(self, *args, **kwargs) -> bool:
        self.calls += 1
        if self.calls <= self.down:
            return False
        self.ok.set()
        return True

    def deregister(self, service_id):
        self.deregistered = True


def _service(registry, monkeypatch):
    monkeypatch.setenv("CONSUL_REREGISTER_S", "0.05")
    svc = Service("svc", ["worker"], with_outbox=False, with_catalog=False)
    svc.registry = registry
    return svc


def test_reintenta_si_consul_no_estaba_listo(monkeypatch):
    reg = FakeRegistry(down=3)
    svc = _service(reg, monkeypatch)
    t = threading.Thread(target=svc._registration_loop, daemon=True)
    t.start()
    assert reg.ok.wait(2), "nunca llegó a registrarse"
    svc.stop()
    t.join(2)
    assert reg.calls >= 4 and reg.deregistered


def test_no_reregistra_tras_stop(monkeypatch):
    reg = FakeRegistry(down=0)
    svc = _service(reg, monkeypatch)
    svc.stop()
    svc._registration_loop()          # con _stopping activo no debe registrar
    assert reg.calls == 0
