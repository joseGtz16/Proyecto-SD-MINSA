"""Pruebas de integración contra la nube privada levantada:

    docker compose -f compose.private-cloud.yaml up -d --build
    pytest tests/integration -m integration -v

Usan los puertos publicados en el host (DWH :5434, catálogo :5435, RabbitMQ :5672/:15672,
gateway :80). No dependen de las fuentes públicas salvo las marcadas 'network'.
"""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import time
import uuid
from pathlib import Path

import pika
import psycopg2
import pytest
import requests
from lxml import etree

from minsa_dist import xmlcodec
from minsa_dist.events import Event
from minsa_dist.two_phase import recover

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
API = os.getenv("API", "http://localhost")
RMQ_API = os.getenv("RMQ_API", "http://localhost:15672")
AMQP = os.getenv("AMQP_URL_HOST", "amqp://minsa:minsa@localhost:5672/%2F")
DW = dict(host="localhost", port=5434, dbname="minsa_dw", user="minsa", password="minsa")
CAT = dict(host="localhost", port=5435, dbname="minsa_catalog", user="minsa", password="minsa")
KEYCLOAK = os.getenv("KEYCLOAK", "http://localhost:8081")


def _token(usuario: str = "operador") -> str:
    r = requests.post(f"{KEYCLOAK}/realms/minsa/protocol/openid-connect/token", timeout=10,
                      data={"grant_type": "password", "client_id": "minsa-api",
                            "username": usuario, "password": usuario})
    r.raise_for_status()
    return r.json()["access_token"]


def _auth() -> dict:
    """Token si el perfil auth está levantado: la suite pasa con AUTH_ENABLED=true o false."""
    try:
        return {"Authorization": f"Bearer {_token()}"}
    except requests.RequestException:
        return {}


def _conn(params, autocommit=False):
    c = psycopg2.connect(**params)
    c.autocommit = autocommit
    return c


@pytest.fixture(scope="module", autouse=True)
def stack_disponible():
    try:
        requests.get(f"{API}/api/v1/services", timeout=5)
    except requests.RequestException:
        pytest.skip("La nube privada no está levantada")


# ── 2PC real: caída del coordinador entre la decisión y la fase 2 ─────────────
CRASHING_COORDINATOR = textwrap.dedent("""
    import sys, psycopg2
    sys.path.insert(0, {common!r})
    from minsa_dist.two_phase import TwoPhaseCoordinator
    DW, CAT = {dw!r}, {cat!r}
    def conn(p):
        c = psycopg2.connect(**p); c.autocommit = False; return c
    parts = {{"dw": conn(DW), "catalog": conn(CAT)}}
    coord = TwoPhaseCoordinator(parts, lambda: conn(CAT), "it-coordinator", fail_point={point!r})
    def work(cur, gid):
        cur["dw"].execute("INSERT INTO it_2pc (k) VALUES (%s)", ({key!r},))
        cur["catalog"].execute("INSERT INTO it_2pc (k) VALUES (%s)", ({key!r},))
    coord.execute("it", work)
""")


@pytest.mark.parametrize("point,esperado", [("after_decision", 1), ("after_prepare", 0)])
def test_2pc_recupera_transacciones_in_doubt(point, esperado):
    for p in (DW, CAT):
        with _conn(p, autocommit=True) as c, c.cursor() as cur:
            cur.execute("CREATE TABLE IF NOT EXISTS it_2pc (k TEXT PRIMARY KEY)")
    key = f"it-{uuid.uuid4().hex[:8]}"
    script = CRASHING_COORDINATOR.format(common=str(ROOT / "services" / "common"), dw=DW, cat=CAT,
                                         point=point, key=key)
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 137, proc.stderr                     # "kill -9" simulado

    with _conn(DW, autocommit=True) as c, c.cursor() as cur:
        cur.execute("SELECT count(*) FROM pg_prepared_xacts WHERE gid LIKE %s", ("%",))
        assert cur.fetchone()[0] >= 1                              # quedó in-doubt

    resolved = recover({"dw": lambda: _conn(DW), "catalog": lambda: _conn(CAT)},
                       lambda: _conn(CAT), "it-recovery", min_age_s=0)
    assert len(resolved) >= 2
    for p in (DW, CAT):                                            # atomicidad: ambos o ninguno
        with _conn(p, autocommit=True) as c, c.cursor() as cur:
            cur.execute("SELECT count(*) FROM it_2pc WHERE k = %s", (key,))
            assert cur.fetchone()[0] == esperado


# ── MOM: mensaje envenenado -> dead-letter ─────────────────────────────────────
def _queue_messages(name: str) -> int:
    r = requests.get(f"{RMQ_API}/api/queues/%2F/{name}", auth=("minsa", "minsa"), timeout=5)
    r.raise_for_status()
    return int(r.json().get("messages", 0))


def test_mensaje_envenenado_termina_en_dead_letter():
    antes = _queue_messages("q.silver.dead")
    conn = pika.BlockingConnection(pika.URLParameters(AMQP))
    conn.channel().basic_publish("minsa.commands", "silver.request.his", b"{no es json")
    conn.close()
    deadline = time.time() + 30
    while time.time() < deadline and _queue_messages("q.silver.dead") <= antes:
        time.sleep(1)
    assert _queue_messages("q.silver.dead") == antes + 1


def test_contrato_incumplido_termina_en_dead_letter():
    antes = _queue_messages("q.gold.dead")
    bad = Event(type="gold.request.star", payload={"step": "platino.star"}, source="it")
    conn = pika.BlockingConnection(pika.URLParameters(AMQP))
    conn.channel().basic_publish("minsa.commands", "gold.request.star", bad.to_json())
    conn.close()
    deadline = time.time() + 30
    while time.time() < deadline and _queue_messages("q.gold.dead") <= antes:
        time.sleep(1)
    assert _queue_messages("q.gold.dead") == antes + 1


# ── Servicio de nombres ────────────────────────────────────────────────────────
def test_paginas_blancas_y_amarillas():
    catalogo = requests.get(f"{API}/api/v1/services", timeout=5).json()
    for svc in ("api-service", "soap-service", "silver-worker", "gold-loader", "realtime-gateway"):
        assert svc in catalogo
    amqp = requests.get(f"{API}/api/v1/services", params={"tag": "protocol:amqp"}, timeout=5).json()
    assert {i["service"] for i in amqp} >= {"ingest-worker", "silver-worker", "gold-loader", "ml-worker"}
    silver = requests.get(f"{API}/api/v1/services/silver-worker", timeout=5).json()
    assert len(silver) >= 2                                        # réplicas sanas


# ── Formatos de intercambio ───────────────────────────────────────────────────
def test_alertas_en_xml_valido():
    r = requests.get(f"{API}/api/v1/alertas", headers={"Accept": "application/xml"}, timeout=30)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/xml")
    xmlcodec.validate(r.content, "alertas.xsd")


def test_cache_distribuida_hit_tras_miss():
    requests.get(f"{API}/api/v1/periodos?nocache={uuid.uuid4()}", timeout=30)
    url = f"{API}/api/v1/periodos?k={uuid.uuid4()}"
    assert requests.get(url, timeout=30).headers["X-Cache"] == "MISS"
    assert requests.get(url, timeout=30).headers["X-Cache"] == "HIT"


def test_wsdl_y_soap_fault():
    wsdl = requests.get(f"{API}/soap?wsdl", timeout=10)
    assert b"MinsaAlertasService" in wsdl.content
    env = ('<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" '
           'xmlns:t="urn:minsa:anemia:soap:v1"><soap:Body><t:Nada/></soap:Body></soap:Envelope>')
    r = requests.post(f"{API}/soap", data=env, headers={"Content-Type": "text/xml"}, timeout=10)
    assert r.status_code == 400
    assert etree.fromstring(r.content).findtext(".//faultcode") == "soap:Client"


def test_soap_via_consul():
    r = requests.get(f"{API}/api/v1/soap-demo/alertas", timeout=30)
    assert r.status_code == 200 and r.json()["via"].startswith("Consul")


# ── Saga mínima de punta a punta (descarga 1 Excel de CIE-10) ─────────────────
@pytest.mark.network
def test_corrida_minima_completa():
    run = requests.post(f"{API}/api/v1/pipeline/runs", json={"sources": ["cie10"]},
                        headers=_auth(), timeout=10).json()
    assert run["expected_steps"] == ["bronze.cie10"]
    deadline = time.time() + 300
    while time.time() < deadline:
        estado = requests.get(f"{API}/api/v1/pipeline/runs/{run['run_id']}", timeout=10).json()
        if estado["status"] != "running":
            break
        time.sleep(3)
    assert estado["status"] == "completed", estado


# ── Tiempo real: AMQP -> RxJS -> WebSocket (a través del gateway nginx) ───────
async def _recibir_corrida(ws_url: str, sources: list) -> tuple:
    import asyncio
    import json

    import websockets

    headers = _auth()
    token = headers.get("Authorization", " ").split(" ", 1)[1]
    async with websockets.connect(f"{ws_url}/ws?token={token}") as todos, \
            websockets.connect(f"{ws_url}/ws?types=pipeline.&token={token}") as filtrado:
        for ws in (todos, filtrado):
            assert json.loads(await ws.recv())["kind"] == "hello"
        resp = await asyncio.to_thread(requests.post, f"{API}/api/v1/pipeline/runs",
                                       json={"sources": sources}, headers=headers, timeout=10)
        run = resp.json()
        rid, vistos, lotes, fin = run["run_id"], [], 0, None
        deadline = time.time() + 300
        while fin is None and time.time() < deadline:
            msg = json.loads(await asyncio.wait_for(todos.recv(), timeout=60))
            if msg["kind"] == "batch":
                lotes += 1
                for e in msg["events"]:
                    if e.get("run_id") == rid:
                        vistos.append(e["type"])
                        if e["type"].startswith("pipeline.run.") and e["type"] != "pipeline.run.requested":
                            fin = e["type"]
        filtrados = []
        while True:                     # lo que haya llegado al cliente filtrado
            try:
                msg = json.loads(await asyncio.wait_for(filtrado.recv(), timeout=2))
            except asyncio.TimeoutError:
                break
            filtrados += [e["type"] for e in msg.get("events", [])] if msg["kind"] == "batch" else []
        return fin, vistos, lotes, filtrados


@pytest.mark.network
def test_websocket_transmite_la_saga_en_vivo():
    import asyncio

    ws_url = API.replace("http", "ws", 1)
    fin, vistos, lotes, filtrados = asyncio.run(_recibir_corrida(ws_url, ["cie10"]))
    assert fin == "pipeline.run.completed", vistos
    assert "pipeline.run.requested" in vistos
    assert "bronze.request.cie10" in vistos                 # copia observada de los comandos
    assert any(t.startswith("bronze.") and ".request." not in t for t in vistos)
    assert lotes >= 1                                       # RxJS agrupa ráfagas en lotes
    assert filtrados and all(t.startswith("pipeline.") for t in filtrados)


# ── Seguridad OIDC (perfil auth: Keycloak; con AUTH_ENABLED=true) ──────────────
def test_oidc_protege_escrituras_y_websocket():
    import asyncio
    import json

    import websockets

    try:
        token = _token()
    except requests.RequestException:
        pytest.skip("Keycloak no está levantado (--profile auth)")
    runs = f"{API}/api/v1/pipeline/runs"
    sin_token = requests.post(runs, json={"sources": ["cie10"]}, timeout=10)
    if sin_token.status_code != 401:
        pytest.skip("AUTH_ENABLED=false en api-service")

    alterado = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")   # firma inválida
    for auth in ("Bearer basura", f"Bearer {alterado}", token):                  # el último sin "Bearer"
        r = requests.post(runs, json={"sources": ["cie10"]}, headers={"Authorization": auth}, timeout=10)
        assert r.status_code == 401, (auth[:20], r.text)
    assert requests.get(f"{API}/api/v1/periodos", timeout=30).status_code == 200    # lectura pública

    ok = requests.post(runs, json={"sources": ["cie10"]},
                       headers={"Authorization": f"Bearer {token}"}, timeout=10)
    assert ok.status_code in (200, 201, 202), ok.text
    assert ok.json()["run_id"]

    # RBAC: autenticado pero sin el rol 'operador' -> 403 (no 401)
    analista = {"Authorization": f"Bearer {_token('analista')}"}
    r = requests.post(runs, json={"sources": ["cie10"]}, headers=analista, timeout=10)
    assert r.status_code == 403 and "operador" in r.json()["detail"]
    r = requests.post(f"{API}/api/v1/simular/alerta", headers=analista, timeout=120,
                      json={"departamento": "AMAZONAS", "reduccion_stock": 50})
    assert r.status_code == 200, r.text                   # 'analista' sí puede simular

    # Máquina a máquina (Airflow): OAuth2 client credentials con cuenta de servicio
    m2m = requests.post(f"{KEYCLOAK}/realms/minsa/protocol/openid-connect/token", timeout=10,
                        data={"grant_type": "client_credentials", "client_id": "minsa-airflow",
                              "client_secret": "minsa-airflow-secret"}).json()["access_token"]
    r = requests.post(runs, json={"sources": ["cie10"]},
                      headers={"Authorization": f"Bearer {m2m}"}, timeout=10)
    assert r.status_code in (200, 201, 202), r.text

    async def ws():
        url = API.replace("http", "ws", 1) + "/ws"
        async with websockets.connect(url) as anon:
            with pytest.raises(websockets.ConnectionClosed) as exc:
                await asyncio.wait_for(anon.recv(), timeout=10)
            assert exc.value.rcvd.code == 4401
        async with websockets.connect(f"{url}?token={token}") as autenticado:
            assert json.loads(await asyncio.wait_for(autenticado.recv(), 10))["kind"] == "hello"

    asyncio.run(ws())
