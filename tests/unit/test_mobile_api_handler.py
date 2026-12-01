"""Lambda mobile_api: entradas validadas, correo sin inyeccion de HTML, LIKE seguro y errores sin fuga de detalles."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("boto3")
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def h():
    mp = pytest.MonkeyPatch()
    mp.setenv("DEPLOY_TARGET", "private")             # _secret() lee del entorno, sin Secrets Manager
    mp.setenv("SES_SENDER", "remitente@example.invalid")
    mp.setenv("SES_RECIPIENT", "destino@example.invalid")
    nombre = "mobile_api_handler_bajo_prueba"
    spec = importlib.util.spec_from_file_location(nombre, ROOT / "src" / "01_bronze" / "lambdas" / "mobile_api" / "handler.py")
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[nombre] = modulo
    spec.loader.exec_module(modulo)
    yield modulo
    sys.modules.pop(nombre, None)
    mp.undo()


def _evento(ruta, qs=None, body=None):
    ev = {"routeKey": ruta, "queryStringParameters": qs or {}}
    if body is not None:
        ev["body"] = body if isinstance(body, str) else json.dumps(body)
    return ev


def _llamar(h, ruta, qs=None, body=None):
    r = h.lambda_handler(_evento(ruta, qs, body), None)
    return r["statusCode"], json.loads(r["body"])


# ── LIKE ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("entrada,esperado", [
    ("PUNO", "%PUNO%"),
    ("%", "%\\%%"),                       # un % del usuario NO es un comodin: coincidia con TODO
    ("_", "%\\_%"),
    ("PU%NO_", "%PU\\%NO\\_%"),
    ("a\\b", "%a\\\\b%"),
])
def test_like_neutraliza_los_comodines_del_usuario(h, entrada, esperado):
    assert h._like(entrada) == esperado


# ── correo ───────────────────────────────────────────────────────────────────

class SesFalso:
    enviados: list = []

    def send_email(self, **kw):
        SesFalso.enviados.append(kw)
        return {"MessageId": "id-1"}


class Boto3Falso:
    @staticmethod
    def client(servicio, **kw):
        return SesFalso()


def test_el_correo_escapa_todo_lo_que_viene_de_datos_o_del_usuario(h, monkeypatch):
    """Antes `establecimiento` y `departamento` se insertaban crudos: HTML y enlaces inyectados en un correo institucional."""
    monkeypatch.setattr(h, "boto3", Boto3Falso)
    SesFalso.enviados.clear()
    xss = '<script>alert(1)</script>'
    resultado = {
        "eess_criticos": 1, "umbral_meses": 2,
        "escenario": {"departamento": '"><img src=x onerror=alert(1)>', "reduccion_stock": 10, "incremento_anemia": 5},
        "criticos": [{"establecimiento": xss, "departamento": '<a href="http://malo">clic</a>',
                      "meses_cobertura_actual": 1.0, "meses_cobertura_sim": 0.5}],
        "recomendacion_gemini": "texto",
    }
    h.enviar_alerta_email(resultado)
    html = SesFalso.enviados[0]["Message"]["Body"]["Html"]["Data"]
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "<img src=x" not in html and "&lt;img src=x" in html
    assert '<a href="http://malo">' not in html


# ── validacion de entradas ───────────────────────────────────────────────────

def test_json_invalido_es_400_y_no_500(h):
    assert _llamar(h, "POST /simular/alerta", body="{no es json")[0] == 400


def test_el_cuerpo_debe_ser_un_objeto(h):
    assert _llamar(h, "POST /simular/alerta", body="[1, 2]")[0] == 400


@pytest.mark.parametrize("valor", ["abc", "nan", "inf", "-inf", None, "1e999"])
def test_numeros_invalidos_son_400(h, valor):
    """Antes float('abc') lanzaba y el cliente recibia un 500 con el mensaje de la excepcion."""
    codigo, cuerpo = _llamar(h, "GET /simular", qs={"departamento": "PUNO", "reduccion_stock": valor})
    assert codigo == 400 and "numero" in cuerpo["error"]


def test_departamento_demasiado_largo_es_400(h):
    assert _llamar(h, "GET /simular", qs={"departamento": "A" * 500})[0] == 400


def test_departamento_vacio_es_400(h):
    assert _llamar(h, "GET /simular", qs={"departamento": "   "})[0] == 400


def test_una_simulacion_valida_funciona(h, monkeypatch):
    monkeypatch.setattr(h, "simular", lambda d, r, i: {"eess_criticos": 0, "escenario": {"departamento": d}})
    codigo, cuerpo = _llamar(h, "GET /simular", qs={"departamento": "PUNO", "reduccion_stock": "10"})
    assert codigo == 200 and cuerpo["escenario"]["departamento"] == "PUNO"


# ── sin fuga de detalles ─────────────────────────────────────────────────────

def test_el_error_interno_no_llega_al_cliente(h, monkeypatch, capsys):
    def roto():
        raise RuntimeError("connection to server at 10.1.2.3 port 5439 failed: password authentication failed")
    monkeypatch.setattr(h, "get_alertas", roto)
    codigo, cuerpo = _llamar(h, "GET /alertas")
    assert codigo == 500 and cuerpo == {"error": "error interno"}
    assert "10.1.2.3" in capsys.readouterr().out, "el detalle SI queda en el log, para quien opera"


def test_el_log_no_registra_los_valores_de_la_consulta(h, monkeypatch, capsys):
    monkeypatch.setattr(h, "simular", lambda d, r, i: {"eess_criticos": 0, "escenario": {"departamento": d}})
    _llamar(h, "GET /simular", qs={"departamento": "VALOR-SENSIBLE-123"})
    salida = capsys.readouterr().out
    assert "VALOR-SENSIBLE-123" not in salida and "qs_keys" in salida
