"""soap-service — Servicio web SOAP 1.1 (document/literal) para clientes heredados.

Muchos sistemas del Estado (SIS, RENIEC, SIAF) siguen integrándose por SOAP/XML. Este
microservicio expone las MISMAS consultas que la API REST, pero con:
  - contrato formal WSDL (contracts/soap/minsa.wsdl),
  - mensajes XML en sobre SOAP, con errores como soap:Fault,
  - validación del request contra el esquema embebido en el WSDL.

Implementado con lxml (sin framework) para que el protocolo sea visible: parseo del
sobre, despacho por el elemento raíz del Body, serialización de la respuesta.

    GET  /soap?wsdl   contrato
    POST /soap        Content-Type: text/xml; SOAPAction: "urn:minsa:anemia:soap:v1#<Operacion>"
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Callable, Dict

from fastapi import FastAPI, Request
from fastapi.responses import Response
from lxml import etree

from minsa_dist.db import repo_root
from minsa_dist.logs import jlog
from minsa_dist.service import Service, load_mobile_api

PORT = int(os.getenv("PORT", "8001"))
SOAP_ENV = "http://schemas.xmlsoap.org/soap/envelope/"
TNS = "urn:minsa:anemia:soap:v1"
XSD = "http://www.w3.org/2001/XMLSchema"
WSDL_PATH = repo_root() / "contracts" / "soap" / "minsa.wsdl"

svc = Service("soap-service", tags=["protocol:soap", "format:xml", "wsdl"], port=PORT,
              meta={"wsdl": "/soap?wsdl"}, with_outbox=False, with_catalog=False)
svc.stats.update({"llamadas": 0, "faults": 0})


@asynccontextmanager
async def lifespan(_app):
    svc.start(http_server=False, install_signals=False)   # registro en Consul
    yield
    svc.stop()


app = FastAPI(title="MINSA SOAP", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


class SoapFault(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def _request_schema() -> etree.XMLSchema:
    wsdl = etree.parse(str(WSDL_PATH))
    schema_el = wsdl.find(f".//{{{XSD}}}schema")
    return etree.XMLSchema(etree.fromstring(etree.tostring(schema_el)))


REQUEST_SCHEMA = _request_schema()


def _q(name: str) -> str:
    return f"{{{TNS}}}{name}"


def _text(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return format(Decimal(repr(value)), "f")
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def _child(parent, name: str, value) -> None:
    if value is None or value == "":
        return
    etree.SubElement(parent, _q(name)).text = _text(value)


def _arg(body_el, name: str, default: str = "") -> str:
    el = body_el.find(_q(name))
    return (el.text or "").strip() if el is not None else default


# ── Operaciones ──────────────────────────────────────────────────────────────
def op_consultar_alertas(req) -> etree._Element:
    region = _arg(req, "region").upper()
    data = load_mobile_api().get_alertas()
    resp = etree.Element(_q("ConsultarAlertasResponse"), nsmap={"tns": TNS})
    eess = [e for e in data.get("establecimientos", [])
            if not region or region in str(e.get("departamento", "")).upper()]
    _child(resp, "total", len(eess))
    _child(resp, "umbral_meses", data.get("umbral_meses", 0))
    for e in eess:
        el = etree.SubElement(resp, _q("establecimiento"))
        for f in ("codigo_renipress", "establecimiento", "departamento", "periodo", "nivel",
                  "meses_cobertura_min", "riesgo_max", "n_medicamentos"):
            _child(el, f, e.get(f))
    return resp


def op_consultar_prediccion(req) -> etree._Element:
    modelo = _arg(req, "modelo")
    out = load_mobile_api().get_predicciones(modelo, _arg(req, "region") or None,
                                             _arg(req, "periodo") or None)
    if "error" in out:
        raise SoapFault("soap:Client", out["error"])
    resp = etree.Element(_q("ConsultarPrediccionResponse"), nsmap={"tns": TNS})
    _child(resp, "modelo", modelo)
    _child(resp, "total", out["total"])
    for p in out["predicciones"]:
        el = etree.SubElement(resp, _q("prediccion"))
        for f in ("codigo_renipress", "establecimiento", "departamento", "periodo", "prediccion", "score"):
            _child(el, f, p.get(f))
    return resp


def op_consultar_stock(req) -> etree._Element:
    codigo = _arg(req, "codigo_renipress")
    rows = load_mobile_api()._query("""
        SELECT m.codigo_med, m.nombre_med, m.categoria_med, TO_CHAR(t.fecha, 'YYYYMM') AS periodo,
               h.stock_total, h.meses_cobertura, h.indicador
        FROM hecho_stock_medicamento h
        JOIN dim_establecimiento e ON e.id_establecimiento = h.id_establecimiento
        JOIN dim_medicamento m ON m.id_medicamento = h.id_medicamento
        JOIN dim_tiempo t ON t.id_tiempo = h.id_tiempo
        WHERE LTRIM(e.codigo_renipress, '0') = LTRIM(%s, '0')
          AND t.fecha = (SELECT MAX(t2.fecha) FROM hecho_stock_medicamento h2
                         JOIN dim_tiempo t2 ON t2.id_tiempo = h2.id_tiempo)
        ORDER BY m.categoria_med, m.nombre_med
    """, (codigo,))
    resp = etree.Element(_q("ConsultarStockResponse"), nsmap={"tns": TNS})
    _child(resp, "codigo_renipress", codigo)
    for r in rows:
        el = etree.SubElement(resp, _q("medicamento"))
        for f in ("codigo_med", "nombre_med", "categoria_med", "periodo", "stock_total",
                  "meses_cobertura", "indicador"):
            _child(el, f, r.get(f))
    return resp


OPERATIONS: Dict[str, Callable] = {
    "ConsultarAlertas": op_consultar_alertas,
    "ConsultarPrediccion": op_consultar_prediccion,
    "ConsultarStock": op_consultar_stock,
}


# ── Sobre SOAP ───────────────────────────────────────────────────────────────
def envelope(payload: etree._Element) -> bytes:
    env = etree.Element(f"{{{SOAP_ENV}}}Envelope", nsmap={"soap": SOAP_ENV, "tns": TNS})
    body = etree.SubElement(env, f"{{{SOAP_ENV}}}Body")
    body.append(payload)
    return etree.tostring(env, xml_declaration=True, encoding="UTF-8", pretty_print=True)


def fault(code: str, message: str) -> bytes:
    f = etree.Element(f"{{{SOAP_ENV}}}Fault")
    etree.SubElement(f, "faultcode").text = code
    etree.SubElement(f, "faultstring").text = message
    etree.SubElement(f, "faultactor").text = svc.service_id
    return envelope(f)


def dispatch(raw: bytes) -> bytes:
    try:
        doc = etree.fromstring(raw, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    except etree.XMLSyntaxError as exc:
        raise SoapFault("soap:Client", f"XML mal formado: {exc}") from exc
    body = doc.find(f"{{{SOAP_ENV}}}Body")
    if doc.tag != f"{{{SOAP_ENV}}}Envelope" or body is None or len(body) == 0:
        raise SoapFault("soap:Client", "Se esperaba soap:Envelope/soap:Body con un elemento")
    req = body[0]
    op = etree.QName(req).localname
    if etree.QName(req).namespace != TNS or op not in OPERATIONS:
        raise SoapFault("soap:Client", f"Operación desconocida: {req.tag}")
    if not REQUEST_SCHEMA.validate(etree.fromstring(etree.tostring(req))):
        raise SoapFault("soap:Client", f"Request inválido: {REQUEST_SCHEMA.error_log.last_error}")
    jlog("Llamada SOAP", source=svc.name, operacion=op)
    return envelope(OPERATIONS[op](req))


@app.get("/health", include_in_schema=False)
def health():
    return {"status": "ok", "service": svc.name, "instance": svc.service_id}


@app.get("/soap")
def wsdl(request: Request):
    address = os.getenv("SOAP_PUBLIC_URL") or f"{str(request.base_url).rstrip('/')}/soap"
    text = WSDL_PATH.read_text(encoding="utf-8").replace("http://localhost/soap", address)
    return Response(content=text, media_type="text/xml; charset=utf-8")


@app.post("/soap")
async def soap(request: Request):
    svc.stats["llamadas"] += 1
    raw = await request.body()
    try:
        return Response(content=dispatch(raw), media_type="text/xml; charset=utf-8")
    except SoapFault as exc:
        svc.stats["faults"] += 1
        status = 400 if exc.code == "soap:Client" else 500
        return Response(content=fault(exc.code, exc.message), status_code=status,
                        media_type="text/xml; charset=utf-8")
    except Exception as exc:  # noqa: BLE001
        svc.stats["faults"] += 1
        jlog("Error interno SOAP", source=svc.name, level="ERROR", error=str(exc))
        return Response(content=fault("soap:Server", str(exc)), status_code=500,
                        media_type="text/xml; charset=utf-8")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="warning")
