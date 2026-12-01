"""Esqueleto común de un microservicio Python de la nube privada.

Cada servicio:
  1. Aplica el esquema del catálogo (idempotente).
  2. Expone /health (HTTP) para Consul y para las probes de Kubernetes.
  3. Se registra en Consul con nombre, tags y metadatos (páginas blancas/amarillas).
  4. Arranca el relay del outbox (publica mensajes pendientes en RabbitMQ).
  5. Se desregistra limpiamente al recibir SIGTERM (docker stop / kubectl delete pod).
"""
from __future__ import annotations

import json
import os
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional

from .db import apply_catalog_schema
from .discovery import ServiceRegistry
from .logs import INSTANCE, jlog
from .outbox import OutboxRelay


def amqp_url() -> str:
    return os.getenv("AMQP_URL", "amqp://minsa:minsa@rabbitmq:5672/%2F")


def add_src_paths() -> None:
    """Hace importable la lógica de dominio existente (src/) sin copiarla."""
    root = os.getenv("REPO_ROOT", "/app")
    for rel in ("src/01_bronze/common", "src/02_silver", "src/03_gold", "src/ml", "src"):
        path = os.path.join(root, rel)
        if os.path.isdir(path) and path not in sys.path:
            sys.path.insert(0, path)


def load_mobile_api():
    """Importa la lógica de la Lambda monolítica mobile_api SIN modificarla.

    Los microservicios (api-service, ml-worker/simulación, soap-service) reutilizan sus
    funciones de consulta: la descomposición del monolito es por despliegue y
    responsabilidad, no por reescritura del dominio.
    """
    import importlib.util

    name = "mobile_api_handler"
    if name in sys.modules:
        return sys.modules[name]
    path = os.path.join(os.getenv("REPO_ROOT", "/app"), "src", "01_bronze", "lambdas",
                        "mobile_api", "handler.py")
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"no se puede cargar {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class Service:
    def __init__(self, name: str, tags: List[str], port: int = 8080,
                 meta: Optional[Dict[str, str]] = None, with_outbox: bool = True,
                 with_catalog: bool = True):
        self.name, self.tags, self.port = name, tags, port
        self.meta = {"instance": INSTANCE, **(meta or {})}
        self.service_id = f"{name}-{INSTANCE}"
        self.registry = ServiceRegistry()
        self.with_outbox, self.with_catalog = with_outbox, with_catalog
        self.relay: Optional[OutboxRelay] = None
        self.stats: Dict[str, object] = {}
        self._stop_callbacks: List[Callable[[], None]] = []
        self._stopping = threading.Event()
        os.environ.setdefault("SERVICE_NAME", name)

    @property
    def worker(self) -> str:
        return self.service_id

    def on_stop(self, cb: Callable[[], None]) -> None:
        self._stop_callbacks.append(cb)

    def _health_server(self) -> None:
        svc = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                if self.path not in ("/health", "/info"):
                    self.send_response(404)
                    self.end_headers()
                    return
                body: Dict[str, Any] = {"status": "ok", "service": svc.name, "instance": INSTANCE,
                                        "tags": svc.tags}
                if self.path == "/info":
                    body.update({"stats": svc.stats,
                                 "outbox_published": svc.relay.published if svc.relay else None})
                data = json.dumps(body, default=str).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):  # silencia el log por request
                return

        server = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        threading.Thread(target=server.serve_forever, name="health", daemon=True).start()

    def start(self, http_server: bool = True, install_signals: bool = True) -> "Service":
        if self.with_catalog:
            apply_catalog_schema()
        if os.getenv("AWS_ENDPOINT_URL_S3") and os.getenv("S3_BUCKET"):
            self._ensure_bucket()
        if http_server:
            self._health_server()
        if self.registry.enabled:
            threading.Thread(target=self._registration_loop, name="consul-register",
                             daemon=True).start()
        if self.with_outbox:
            from .pipeline import reap_abandoned_steps    # import perezoso: pipeline importa outbox
            # El relay ejecuta cada ~30 s el reaper: recupera los pasos cuyo worker murió (lease vencido).
            def _reaper() -> None:
                reap_abandoned_steps(self.name)

            self.relay = OutboxRelay(amqp_url(), self.name, on_tick=_reaper)
            self.relay.start()
        if install_signals:                 # en api-service las señales las maneja uvicorn
            for sig in (signal.SIGTERM, signal.SIGINT):
                signal.signal(sig, self._handle_signal)
        jlog("Servicio iniciado", source=self.name, service_id=self.service_id, tags=self.tags)
        return self

    def _registration_loop(self) -> None:
        """Anti-entropía con el registro: reafirma el registro cada CONSUL_REREGISTER_S.

        Un registro único al arrancar se pierde si Consul aún no estaba listo (en k8s todos
        los pods arrancan a la vez) o si Consul se reinicia (modo dev = estado en memoria).
        Solo se loguean las transiciones registrado <-> no registrado.
        """
        period = float(os.getenv("CONSUL_REREGISTER_S", "30"))
        registered: Optional[bool] = None
        while not self._stopping.is_set():
            ok = self.registry.register(self.name, self.service_id, self.port, self.tags,
                                        self.meta, quiet=registered is not None)
            if registered is not None and ok != registered:
                jlog("Registrado en Consul" if ok else "Registro en Consul perdido; reintentando",
                     source=self.name, level="INFO" if ok else "WARNING",
                     service_id=self.service_id)
            registered = ok
            self._stopping.wait(period if ok else min(3.0, period))

    def _ensure_bucket(self, attempts: int = 30) -> None:
        """Nube privada: crea el bucket en SeaweedFS si no existe (idempotente)."""
        import time

        from .storage import ensure_bucket

        for i in range(1, attempts + 1):
            try:
                ensure_bucket(os.environ["S3_BUCKET"])
                return
            except Exception as exc:  # noqa: BLE001 — SeaweedFS puede arrancar después
                jlog("Almacenamiento de objetos no disponible, reintentando", source=self.name,
                     level="WARNING", intento=i, error=str(exc))
                time.sleep(2)

    def _handle_signal(self, signum, _frame) -> None:
        jlog("Señal recibida; deteniendo servicio", source=self.name, signal=signum)
        self.stop()

    def stop(self) -> None:
        self._stopping.set()                # que el loop no re-registre tras desregistrar
        self.registry.deregister(self.service_id)
        if self.relay:
            self.relay.stop()
        for cb in self._stop_callbacks:
            try:
                cb()
            except Exception:  # noqa: BLE001
                pass
