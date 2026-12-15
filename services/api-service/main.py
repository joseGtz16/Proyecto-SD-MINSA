"""api-service — API REST (FastAPI) de la nube privada: el "middleware web" del sílabo.

Descompone la Lambda monolítica mobile_api en un microservicio de consultas que:
  - reutiliza sus funciones de dominio (sin reescribirlas),
  - negocia formato: JSON (por defecto) o XML validado con XSD (Accept: application/xml),
  - cachea respuestas en Redis (NoSQL clave-valor) e invalida la caché por eventos,
  - delega la simulación al ml-worker por RPC sobre AMQP,
  - crea corridas del pipeline (comandos vía Transactional Outbox),
  - expone el servicio de nombres (Consul) y un cliente SOAP de demostración.

Documentación interactiva (OpenAPI): /api/docs
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from contextlib import asynccontextmanager
from typing import List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from minsa_dist import auth, pipeline, xmlcodec
from minsa_dist.db import connect_catalog
from minsa_dist.events import Event
from minsa_dist.locks import redis_client
from minsa_dist.logs import jlog
from minsa_dist.messaging import EXCHANGE_EVENTS, Consumer, QueueSpec, RpcClient
from minsa_dist.outbox import enqueue
from minsa_dist.service import Service, amqp_url, load_mobile_api

PORT = int(os.getenv("PORT", "8000"))
CACHE_TTL_S = int(os.getenv("CACHE_TTL_S", "120"))
DEPLOY_TARGET = os.getenv("DEPLOY_TARGET", "private")
# Inyeccion de fallos (demo del 2PC): `fail_point` hace que un gold-loader muera con os._exit(137). Apagada por
# defecto: solo el compose local la enciende (ENABLE_FAULT_INJECTION=true). En Kubernetes o en un despliegue
# expuesto debe quedar en false: sin esto, cualquiera con acceso al API podia apagar un worker con un POST.
FAULT_INJECTION = os.getenv("ENABLE_FAULT_INJECTION", "false").lower() in ("1", "true", "yes")
# Cada simulacion (RPC) bloquea un hilo del threadpool de FastAPI hasta RPC_TIMEOUT_S: se acota la concurrencia
# para que unas pocas llamadas lentas no dejen sin hilos al resto del API.
_RPC_SLOTS = threading.BoundedSemaphore(int(os.getenv("RPC_MAX_CONCURRENCY", "8")))
RPC_TIMEOUT_S = float(os.getenv("RPC_TIMEOUT_S", "90"))

svc = Service("api-service", tags=["protocol:rest", "format:json", "format:xml", "gateway:/api"],
              port=PORT, meta={"openapi": "/api/docs"})
svc.stats.update({"cache_hits": 0, "cache_misses": 0, "invalidaciones": 0})


@asynccontextmanager
async def lifespan(_app):
    svc.start(http_server=False, install_signals=False)   # FastAPI ya sirve /health; uvicorn maneja SIGTERM
    threading.Thread(target=_cache_invalidation_consumer, name="cache-invalidation", daemon=True).start()
    yield
    svc.stop()                                            # se desregistra de Consul


app = FastAPI(title="MINSA Anemia — API distribuida", version="2.0.0", lifespan=lifespan,
              docs_url="/api/docs", openapi_url="/api/openapi.json",
              description="Microservicio REST de la nube privada (Sistemas Distribuidos).")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


# ── Seguridad (OIDC/JWT, opcional) ────────────────────────────────────────────
def principal(authorization: Optional[str] = Header(default=None)) -> dict:
    try:
        return auth.verify(authorization)
    except auth.AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


def requiere(rol: str):
    """Dependencia RBAC: 401 si no hay token válido, 403 si el token no trae el rol."""
    def _dep(user: dict = Depends(principal)) -> dict:
        try:
            return auth.require_role(user, rol)
        except auth.Forbidden as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
    return _dep


# Dependencias RBAC como constantes de modulo: asi se evita llamar funciones en los valores por defecto (B008).
REQUIERE_ANALISTA = Depends(requiere("analista"))
REQUIERE_OPERADOR = Depends(requiere("operador"))


# ── Caché distribuida (Redis) ─────────────────────────────────────────────────
def _cache_key(request: Request, fmt: str) -> str:
    raw = f"{request.url.path}?{request.url.query}|{fmt}"
    return "cache:api:" + hashlib.sha1(raw.encode(), usedforsecurity=False).hexdigest()


def _wants_xml(request: Request) -> bool:
    accept = request.headers.get("accept", "")
    return "application/xml" in accept or "text/xml" in accept or request.query_params.get("format") == "xml"


def _render(request: Request, root: str, data: dict, xsd: Optional[str] = None,
            ns: Optional[str] = None) -> Response:
    if _wants_xml(request):
        body = xmlcodec.to_xml(root, data, ns)
        if xsd:
            xmlcodec.validate(body, xsd)
        return Response(content=body, media_type="application/xml")
    return JSONResponse(content=json.loads(json.dumps(data, default=str)))


def cached(request: Request, root: str, producer, xsd: Optional[str] = None,
           ns: Optional[str] = None) -> Response:
    fmt = "xml" if _wants_xml(request) else "json"
    key = _cache_key(request, fmt)
    r = redis_client()
    try:
        hit = r.get(key)
    except Exception:  # noqa: BLE001 — sin Redis la API sigue funcionando (degradación)
        hit = None
    if hit is not None:
        svc.stats["cache_hits"] += 1
        return Response(content=hit, media_type="application/xml" if fmt == "xml" else "application/json",
                        headers={"X-Cache": "HIT"})
    svc.stats["cache_misses"] += 1
    resp = _render(request, root, producer(), xsd, ns)
    try:
        r.set(key, resp.body, ex=CACHE_TTL_S)
    except Exception:  # noqa: BLE001
        pass
    resp.headers["X-Cache"] = "MISS"
    return resp


def invalidate_cache(event: Event):
    r = redis_client()
    keys = list(r.scan_iter("cache:api:*"))
    if keys:
        r.delete(*keys)
    svc.stats["invalidaciones"] += 1
    jlog("Caché invalidada por evento", source=svc.name, evento=event.type, claves=len(keys))


# ── Endpoints de consulta (ex-Lambda mobile_api) ──────────────────────────────
@app.get("/health", include_in_schema=False)
def health():
    return {"status": "ok", "service": svc.name, "instance": svc.service_id}


@app.get("/api/v1/alertas", tags=["consultas"])
def alertas(request: Request):
    """EESS con riesgo de desabastecimiento + anomalías. JSON o XML (alertas.xsd)."""
    return cached(request, "alertas", lambda: load_mobile_api().get_alertas(),
                  xsd="alertas.xsd", ns=xmlcodec.ALERTAS_NS)


@app.get("/api/v1/periodos", tags=["consultas"])
def periodos(request: Request):
    return cached(request, "periodos", lambda: load_mobile_api().get_periodos())


@app.get("/api/v1/predicciones/{modelo}", tags=["consultas"])
def predicciones(request: Request, modelo: str, region: Optional[str] = None,
                 periodo: Optional[str] = None):
    def produce():
        out = load_mobile_api().get_predicciones(modelo, region, periodo)
        if "error" in out:
            raise HTTPException(status_code=400, detail=out["error"])
        return out
    return cached(request, "predicciones", produce)


def _simular(payload: dict) -> dict:
    """RPC al ml-worker: concurrencia acotada y errores mapeados a codigos HTTP.

    El detalle interno (excepciones del worker, hosts, SQL) va al LOG, nunca al cliente.
    """
    if not _RPC_SLOTS.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="demasiadas simulaciones en curso; reintenta en unos segundos")
    try:
        result = RpcClient(amqp_url(), svc.name).call("ml.rpc.simulate", payload, timeout=RPC_TIMEOUT_S)
    except TimeoutError as exc:
        jlog("RPC de simulación sin respuesta", source=svc.name, level="WARNING", error=str(exc))
        raise HTTPException(status_code=504, detail="el servicio de simulación no respondió a tiempo") from exc
    except RuntimeError as exc:                    # sin conexion AMQP tras los reintentos
        jlog("RPC de simulación sin conexión al broker", source=svc.name, level="ERROR", error=str(exc))
        raise HTTPException(status_code=503, detail="servicio de simulación no disponible") from exc
    finally:
        _RPC_SLOTS.release()
    if "error" in result:
        jlog("Simulación rechazada por el ml-worker", source=svc.name, level="WARNING", error=str(result["error"]))
        raise HTTPException(status_code=400, detail="no se pudo simular el escenario con los parámetros indicados")
    return result


@app.get("/api/v1/simular", tags=["simulación (RPC)"])
def simular(request: Request, departamento: str = Query(min_length=1, max_length=80),
            reduccion_stock: float = Query(0, allow_inf_nan=False),
            incremento_anemia: float = Query(0, allow_inf_nan=False)):
    """Invoca al ml-worker por RPC sobre AMQP (request/reply)."""
    result = _simular({"departamento": departamento, "reduccion_stock": reduccion_stock,
                       "incremento_anemia": incremento_anemia})
    return _render(request, "simulacion", result)


class AlertaSimulada(BaseModel):
    departamento: str = Field(min_length=1, max_length=80)
    reduccion_stock: float = Field(default=0, allow_inf_nan=False)
    incremento_anemia: float = Field(default=0, allow_inf_nan=False)


@app.post("/api/v1/simular/alerta", tags=["simulación (RPC)"])
def simular_alerta(body: AlertaSimulada, user: dict = REQUIERE_ANALISTA):
    """Simulación + notificación. Nube privada: evento -> WebSocket. Nube pública: email SES."""
    if DEPLOY_TARGET == "aws" and not auth.enabled():
        raise HTTPException(status_code=403, detail="Activa OIDC para enviar correos")
    result = _simular(body.model_dump())
    if result["eess_criticos"] == 0:
        result["alerta"] = {"enviada": False, "motivo": "sin EESS críticos en el escenario"}
    elif DEPLOY_TARGET == "aws":
        result["alerta"] = load_mobile_api().enviar_alerta_email(result)
    else:
        conn = connect_catalog()
        try:
            with conn.cursor() as cur:
                enqueue(cur, Event(type="alert.simulacion.critical",
                                   payload={"departamento": body.departamento,
                                            "eess_criticos": result["eess_criticos"],
                                            "escenario": result["escenario"],
                                            "solicitado_por": user.get("sub")},
                                   source=svc.service_id))
            conn.commit()
        finally:
            conn.close()
        result["alerta"] = {"enviada": True, "canal": "websocket (alert.simulacion.critical)"}
    return result


# ── Pipeline distribuido (saga coreografiada) ─────────────────────────────────
class RunRequest(BaseModel):
    sources: List[str] = Field(default_factory=lambda: list(pipeline.SOURCES))
    with_ml: bool = False
    fail_point: Optional[str] = Field(default=None, description="after_prepare | after_decision (demo 2PC)")


@app.post("/api/v1/pipeline/runs", status_code=202, tags=["pipeline"])
def create_run(body: RunRequest, user: dict = REQUIERE_OPERADOR,
               idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key", max_length=200)):
    """Crea una corrida. Con la cabecera `Idempotency-Key`, repetir la peticion devuelve la MISMA corrida."""
    unknown = set(body.sources) - set(pipeline.SOURCES)
    if unknown:
        raise HTTPException(status_code=400, detail=f"Fuentes desconocidas: {sorted(unknown)}")
    if body.fail_point not in (None, "after_prepare", "after_decision"):
        raise HTTPException(status_code=400, detail="fail_point inválido")
    if body.fail_point and not FAULT_INJECTION:
        raise HTTPException(status_code=403, detail="la inyección de fallos está desactivada en este despliegue "
                                                    "(ENABLE_FAULT_INJECTION)")
    sample = os.getenv("SAMPLE_MODE", "true").lower() in ("1", "true", "yes")
    run_id = pipeline.create_run(body.sources, sample, body.with_ml, user.get("sub", "anonymous"),
                                 body.fail_point, source=svc.service_id, idempotency_key=idempotency_key)
    return JSONResponse(status_code=202, headers={"Location": f"/api/v1/pipeline/runs/{run_id}"},
                        content={"run_id": run_id, "status": "running",
                                 "expected_steps": pipeline.expected_steps(body.sources, body.with_ml)})


@app.get("/api/v1/pipeline/runs", tags=["pipeline"])
def list_runs(limit: int = Query(20, ge=1, le=200)):
    return json.loads(json.dumps(pipeline.list_runs(limit), default=str))


@app.get("/api/v1/pipeline/runs/{run_id}", tags=["pipeline"])
def get_run(request: Request, run_id: uuid.UUID):
    run = pipeline.get_run(str(run_id))          # uuid.UUID: un id mal formado es 422, no un 500 de la base de datos
    if not run:
        raise HTTPException(status_code=404, detail="corrida no encontrada")
    return _render(request, "run", run)


# ── Servicio de nombres (Consul) ──────────────────────────────────────────────
@app.get("/api/v1/services", tags=["naming"])
def services(tag: Optional[str] = None):
    """Sin tag: catálogo (páginas blancas). Con tag: búsqueda por capacidad (páginas amarillas)."""
    reg = svc.registry
    if not reg.enabled:
        raise HTTPException(status_code=503, detail="Consul no configurado")
    if tag:
        return [vars(i) for i in reg.find_by_tag(tag)]
    return reg.services()


@app.get("/api/v1/services/{name}", tags=["naming"])
def resolve(name: str):
    instances = svc.registry.resolve(name)
    if not instances:
        raise HTTPException(status_code=404, detail=f"sin instancias sanas de '{name}'")
    return [vars(i) | {"url": i.url} for i in instances]


@app.get("/api/v1/soap-demo/alertas", tags=["naming"])
def soap_demo(region: Optional[str] = None):
    """Cliente SOAP (zeep): resuelve soap-service por NOMBRE en Consul y consume su WSDL."""
    from zeep import Client

    base = svc.registry.pick("soap-service", fallback_url=os.getenv("SOAP_URL", "http://soap-service:8001"))
    client = Client(f"{base}/soap?wsdl")
    service = client.create_service("{urn:minsa:anemia:soap:v1}MinsaAlertasBinding", f"{base}/soap")
    result = service.ConsultarAlertas(region=region or "")
    from zeep.helpers import serialize_object

    return {"resuelto_en": base, "via": "Consul + SOAP 1.1", "respuesta": serialize_object(result, dict)}


def _cache_invalidation_consumer() -> None:
    consumer = Consumer(amqp_url(), f"{svc.name}-cache", prefetch=10)
    consumer.add(QueueSpec("q.api.cache-invalidation",
                           [(EXCHANGE_EVENTS, "gold.completed.*"), (EXCHANGE_EVENTS, "pipeline.run.*")],
                           retry_delay_ms=1000, max_retries=1), invalidate_cache)
    svc.on_stop(consumer.stop)
    consumer.run()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="warning")
