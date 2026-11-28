import importlib.util
import sys
from pathlib import Path

import pytest
from lxml import etree

ROOT = Path(__file__).resolve().parents[2]
SOAP_ENV = "http://schemas.xmlsoap.org/soap/envelope/"
TNS = "urn:minsa:anemia:soap:v1"


class FakeMobileApi:
    @staticmethod
    def get_alertas():
        return {"umbral_meses": 2.0, "establecimientos": [
            {"codigo_renipress": "1", "departamento": "PUNO", "nivel": "rojo", "riesgo_max": 0.8},
            {"codigo_renipress": "2", "departamento": "LORETO", "nivel": "rojo", "riesgo_max": None},
        ]}

    @staticmethod
    def get_predicciones(modelo, region, periodo):
        if modelo not in ("anemia", "digemid", "anomalias"):
            return {"error": "modelo inválido"}
        return {"total": 1, "predicciones": [{"codigo_renipress": "1", "prediccion": "Normal", "score": 0.7}]}


@pytest.fixture(scope="module")
def soap():
    spec = importlib.util.spec_from_file_location("soap_main", ROOT / "services" / "soap-service" / "main.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["soap_main"] = mod
    spec.loader.exec_module(mod)
    mod.load_mobile_api = lambda: FakeMobileApi
    return mod


def envelope(body: str) -> bytes:
    return (f'<soap:Envelope xmlns:soap="{SOAP_ENV}" xmlns:tns="{TNS}"><soap:Body>{body}'
            f"</soap:Body></soap:Envelope>").encode()


def test_wsdl_es_xml_valido_y_declara_las_operaciones():
    wsdl = etree.parse(str(ROOT / "contracts" / "soap" / "minsa.wsdl"))
    ops = {o.get("name") for o in wsdl.iter("{http://schemas.xmlsoap.org/wsdl/}operation")}
    assert {"ConsultarAlertas", "ConsultarPrediccion", "ConsultarStock"} <= ops


def test_consultar_alertas_filtra_por_region(soap):
    out = etree.fromstring(soap.dispatch(envelope("<tns:ConsultarAlertas><tns:region>puno</tns:region>"
                                                  "</tns:ConsultarAlertas>")))
    resp = out.find(f"{{{SOAP_ENV}}}Body/{{{TNS}}}ConsultarAlertasResponse")
    assert resp.find(f"{{{TNS}}}total").text == "1"
    assert [e.findtext(f"{{{TNS}}}codigo_renipress") for e in resp.findall(f"{{{TNS}}}establecimiento")] == ["1"]


def test_respuesta_cumple_el_esquema_del_wsdl(soap):
    out = etree.fromstring(soap.dispatch(envelope("<tns:ConsultarPrediccion><tns:modelo>anemia</tns:modelo>"
                                                  "</tns:ConsultarPrediccion>")))
    payload = out.find(f"{{{SOAP_ENV}}}Body")[0]
    assert soap.REQUEST_SCHEMA.validate(etree.fromstring(etree.tostring(payload)))


@pytest.mark.parametrize("body,msg", [
    ("<tns:Inexistente/>", "Operación desconocida"),
    ("<tns:ConsultarPrediccion/>", "Request inválido"),            # falta 'modelo' (obligatorio)
    ("<tns:ConsultarPrediccion><tns:modelo>x</tns:modelo></tns:ConsultarPrediccion>", "modelo inválido"),
])
def test_errores_de_cliente_son_soap_fault(soap, body, msg):
    with pytest.raises(soap.SoapFault, match=msg) as exc:
        soap.dispatch(envelope(body))
    assert exc.value.code == "soap:Client"


def test_xml_mal_formado(soap):
    with pytest.raises(soap.SoapFault, match="mal formado"):
        soap.dispatch(b"<soap:Envelope")
