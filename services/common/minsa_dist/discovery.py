"""Servicio de nombres y descubrimiento de servicios con Consul (HTTP API).

Analogía con el sílabo (semana 7):
  - Páginas blancas: resolver un servicio por su NOMBRE  -> resolve("soap-service")
  - Páginas amarillas: buscar por ATRIBUTOS/capacidad    -> find_by_tag("protocol:soap")
  - DNS: Consul también responde <servicio>.service.consul (puerto 8600), y
    Docker/Kubernetes dan DNS interno por nombre de servicio (CoreDNS en k8s).

Cada instancia se registra al arrancar con su IP, puerto, tags y un health check
HTTP; Consul solo devuelve instancias sanas (transparencia de fallos y de
replicación para el cliente). Si CONSUL_HTTP_ADDR no está definido, el registro
es un no-op y los clientes caen al DNS del orquestador.
"""
from __future__ import annotations

import os
import socket
from dataclasses import dataclass
from typing import Dict, List, Optional

import requests

from .logs import jlog


@dataclass
class Instance:
    service: str
    id: str
    address: str
    port: int
    tags: List[str]
    meta: Dict[str, str]

    @property
    def url(self) -> str:
        return f"http://{self.address}:{self.port}"


def local_ip() -> str:
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return "127.0.0.1"


class ServiceRegistry:
    def __init__(self, addr: Optional[str] = None, timeout: float = 3.0):
        self.addr = addr if addr is not None else os.getenv("CONSUL_HTTP_ADDR", "")
        self.timeout = timeout

    @property
    def enabled(self) -> bool:
        return bool(self.addr)

    def _url(self, path: str) -> str:
        base = self.addr if self.addr.startswith("http") else f"http://{self.addr}"
        return f"{base}{path}"

    # ── Registro (lado servidor) ──────────────────────────────────────────────
    def register(self, name: str, service_id: str, port: int, tags: List[str],
                 meta: Optional[Dict[str, str]] = None, address: Optional[str] = None,
                 health_path: str = "/health", quiet: bool = False) -> bool:
        """PUT idempotente: repetirlo con el mismo ID solo reafirma el registro."""
        if not self.enabled:
            return False
        address = address or local_ip()
        body = {
            "Name": name,
            "ID": service_id,
            "Address": address,
            "Port": port,
            "Tags": tags,
            "Meta": {k: str(v) for k, v in (meta or {}).items()},
            "Check": {
                "HTTP": f"http://{address}:{port}{health_path}",
                "Interval": "10s",
                "Timeout": "3s",
                "DeregisterCriticalServiceAfter": "1m",
            },
        }
        try:
            r = requests.put(self._url("/v1/agent/service/register"), json=body, timeout=self.timeout)
            r.raise_for_status()
            if not quiet:
                jlog("Registrado en Consul", source=name, service_id=service_id, address=address,
                     port=port, tags=tags)
            return True
        except requests.RequestException as exc:
            if not quiet:
                jlog("No se pudo registrar en Consul", source=name, level="WARNING", error=str(exc))
            return False

    def deregister(self, service_id: str) -> None:
        if not self.enabled:
            return
        try:
            requests.put(self._url(f"/v1/agent/service/deregister/{service_id}"), timeout=self.timeout)
        except requests.RequestException:
            pass

    # ── Resolución (lado cliente) ─────────────────────────────────────────────
    def resolve(self, name: str, tag: Optional[str] = None) -> List[Instance]:
        """Páginas blancas: instancias SANAS de un servicio por nombre."""
        params = {"passing": "true"}
        if tag:
            params["tag"] = tag
        r = requests.get(self._url(f"/v1/health/service/{name}"), params=params, timeout=self.timeout)
        r.raise_for_status()
        out = []
        for entry in r.json():
            svc = entry["Service"]
            out.append(Instance(service=svc["Service"], id=svc["ID"],
                                address=svc["Address"] or entry["Node"]["Address"],
                                port=svc["Port"], tags=svc.get("Tags") or [],
                                meta=svc.get("Meta") or {}))
        return out

    def services(self) -> Dict[str, List[str]]:
        """Catálogo completo: nombre -> tags."""
        r = requests.get(self._url("/v1/catalog/services"), timeout=self.timeout)
        r.raise_for_status()
        return {k: v for k, v in r.json().items() if k != "consul"}

    def find_by_tag(self, tag: str) -> List[Instance]:
        """Páginas amarillas: todas las instancias sanas que ofrecen una capacidad (tag)."""
        found: List[Instance] = []
        for name, tags in self.services().items():
            if tag in tags:
                found.extend(self.resolve(name, tag=tag))
        return found

    def pick(self, name: str, fallback_url: Optional[str] = None) -> str:
        """URL de una instancia sana (balanceo aleatorio simple); fallback al DNS del orquestador."""
        import random

        if self.enabled:
            try:
                instances = self.resolve(name)
                if instances:
                    return random.choice(instances).url
            except requests.RequestException as exc:
                jlog("Consul no disponible; usando DNS", level="WARNING", servicio=name, error=str(exc))
        if fallback_url:
            return fallback_url
        raise LookupError(f"No hay instancias sanas de '{name}'")
