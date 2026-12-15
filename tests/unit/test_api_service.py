"""api-service: inyeccion de fallos controlada, validacion de entradas y errores sin fuga de detalles internos."""
from __future__ import annotations

import importlib.util
import sys
import threading
import uuid
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def api():
    mp = pytest.MonkeyPatch()
    mp.setenv("AUTH_ENABLED", "false")
    mp.delenv("CONSUL_HTTP_ADDR", raising=False)
    nombre = "api_service_bajo_prueba"
    spec = importlib.util.spec_from_file_location(nombre, ROOT / "services" / "api-service" / "main.py")
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[nombre] = modulo        # Pydantic resuelve las anotaciones (RunRequest...) buscando el modulo aqui
    spec.loader.exec_module(modulo)
    yield modulo
    sys.modules.pop(nombre, None)
    mp.undo()


@pytest.fixture()
def client(api):
    return TestClient(api.app)          # sin `with`: no se ejecuta el lifespan (no hay Consul ni RabbitMQ)


class RpcFalso:
    """Sustituye a RpcClient. `resultado` puede ser un dict o una excepcion a lanzar."""
    resultado: object = {"eess_criticos": 0, "escenario": "x"}

    def __init__(self, *args, **kwargs):
        pass

    def call(self, *args, **kwargs):
        if isinstance(self.resultado, Exception):
            raise self.resultado
        return self.resultado


@pytest.fixture()
def rpc(api, monkeypatch):
    monkeypatch.setattr(api, "RpcClient", RpcFalso)
    return RpcFalso


# ── inyeccion de fallos ──────────────────────────────────────────────────────

def test_fail_point_se_rechaza_con_403_si_la_inyeccion_de_fallos_esta_apagada(client, api, monkeypatch):
    """Antes cualquiera con acceso al API podia apagar un gold-loader con un POST (os._exit(137))."""
    monkeypatch.setattr(api, "FAULT_INJECTION", False)
    monkeypatch.setattr(api.pipeline, "create_run", lambda *a, **k: pytest.fail("no debe crearse la corrida"))
    r = client.post("/api/v1/pipeline/runs", json={"fail_point": "after_prepare"})
    assert r.status_code == 403 and "ENABLE_FAULT_INJECTION" in r.json()["detail"]


def test_fail_point_se_acepta_si_la_inyeccion_de_fallos_esta_encendida(client, api, monkeypatch):
    llamadas = []
    monkeypatch.setattr(api, "FAULT_INJECTION", True)
    monkeypatch.setattr(api.pipeline, "create_run", lambda *a, **k: llamadas.append((a, k)) or "run-1")
    r = client.post("/api/v1/pipeline/runs", json={"fail_point": "after_decision"})
    assert r.status_code == 202 and llamadas[0][0][4] == "after_decision"


def test_una_corrida_normal_no_necesita_la_inyeccion_de_fallos(client, api, monkeypatch):
    monkeypatch.setattr(api, "FAULT_INJECTION", False)
    monkeypatch.setattr(api.pipeline, "create_run", lambda *a, **k: "run-2")
    assert client.post("/api/v1/pipeline/runs", json={"sources": ["sien_his"]}).status_code == 202


def test_un_fail_point_invalido_es_400(client, api, monkeypatch):
    monkeypatch.setattr(api, "FAULT_INJECTION", True)
    assert client.post("/api/v1/pipeline/runs", json={"fail_point": "nunca"}).status_code == 400


def test_fuentes_desconocidas_son_400(client):
    assert client.post("/api/v1/pipeline/runs", json={"sources": ["inventada"]}).status_code == 400


def test_idempotency_key_se_propaga_a_la_creacion_de_la_corrida(client, api, monkeypatch):
    capturado = {}
    monkeypatch.setattr(api.pipeline, "create_run", lambda *a, **k: capturado.update(k) or "run-3")
    client.post("/api/v1/pipeline/runs", json={}, headers={"Idempotency-Key": "clave-123"})
    assert capturado["idempotency_key"] == "clave-123"


# ── validacion de entradas (antes: 500) ──────────────────────────────────────

@pytest.mark.parametrize("limit,esperado", [(0, 422), (-5, 422), (201, 422), (1, 200), (200, 200)])
def test_limit_acotado_entre_1_y_200(client, api, monkeypatch, limit, esperado):
    monkeypatch.setattr(api.pipeline, "list_runs", lambda n: [])
    assert client.get(f"/api/v1/pipeline/runs?limit={limit}").status_code == esperado


def test_run_id_mal_formado_es_422_y_no_un_500_de_la_base_de_datos(client):
    assert client.get("/api/v1/pipeline/runs/no-es-un-uuid").status_code == 422


def test_run_id_inexistente_es_404(client, api, monkeypatch):
    monkeypatch.setattr(api.pipeline, "get_run", lambda rid: None)
    assert client.get(f"/api/v1/pipeline/runs/{uuid.uuid4()}").status_code == 404


@pytest.mark.parametrize("valor", ["nan", "inf", "-inf"])
def test_numeros_no_finitos_se_rechazan(client, rpc, valor):
    assert client.get(f"/api/v1/simular?departamento=PUNO&reduccion_stock={valor}").status_code == 422
    r = client.post("/api/v1/simular/alerta", content=f'{{"departamento": "PUNO", "reduccion_stock": {valor}}}',
                    headers={"Content-Type": "application/json"})
    assert r.status_code == 422


def test_departamento_vacio_o_enorme_se_rechaza(client, rpc):
    assert client.get("/api/v1/simular?departamento=").status_code == 422
    assert client.get("/api/v1/simular?departamento=" + "A" * 200).status_code == 422


# ── errores del RPC: codigos correctos y SIN fuga de detalles ────────────────

def test_simulacion_correcta(client, rpc):
    rpc.resultado = {"eess_criticos": 3, "escenario": "ok"}
    r = client.get("/api/v1/simular?departamento=PUNO")
    assert r.status_code == 200 and r.json()["eess_criticos"] == 3


def test_timeout_del_rpc_es_504(client, rpc):
    rpc.resultado = TimeoutError("RPC ml.rpc.simulate sin respuesta en 90s")
    assert client.get("/api/v1/simular?departamento=PUNO").status_code == 504


def test_sin_conexion_al_broker_es_503(client, rpc):
    rpc.resultado = RuntimeError("No se pudo conectar a RabbitMQ tras 3 intentos: amqp://minsa:secreto@rabbitmq")
    r = client.get("/api/v1/simular?departamento=PUNO")
    assert r.status_code == 503 and "secreto" not in r.text and "rabbitmq" not in r.text


def test_el_error_interno_del_worker_no_se_filtra_al_cliente(client, rpc):
    rpc.resultado = {"error": 'connection to server at "10.0.0.5", port 5432 failed: FATAL password authentication failed'}
    r = client.get("/api/v1/simular?departamento=PUNO")
    assert r.status_code == 400
    assert "10.0.0.5" not in r.text and "password" not in r.text.lower() and "5432" not in r.text


def test_demasiadas_simulaciones_a_la_vez_se_limitan_con_429(client, api, rpc, monkeypatch):
    """Cada llamada bloquea un hilo hasta 90 s: unas pocas lentas dejarian sin hilos al resto del API."""
    monkeypatch.setattr(api, "_RPC_SLOTS", threading.BoundedSemaphore(1))
    api._RPC_SLOTS.acquire()                                         # el unico hueco esta ocupado
    assert client.get("/api/v1/simular?departamento=PUNO").status_code == 429


def test_el_hueco_de_concurrencia_se_libera_incluso_si_el_rpc_falla(client, api, rpc, monkeypatch):
    monkeypatch.setattr(api, "_RPC_SLOTS", threading.BoundedSemaphore(1))
    rpc.resultado = TimeoutError("lento")
    assert client.get("/api/v1/simular?departamento=PUNO").status_code == 504
    assert api._RPC_SLOTS.acquire(blocking=False), "el semaforo debe liberarse en el finally"


def test_correo_aws_bloqueado_sin_oidc(api, client, monkeypatch):
    monkeypatch.setattr(api, "DEPLOY_TARGET", "aws")
    monkeypatch.setenv("AUTH_ENABLED", "false")
    monkeypatch.setattr(api, "_simular", lambda body: pytest.fail("No debe ejecutar RPC"))
    assert client.post("/api/v1/simular/alerta", json={"departamento": "PUNO"}).status_code == 403
