"""
AWS Lambda handler — API REST para la app móvil MINSA (via API Gateway HTTP)
=============================================================================
Intermediario entre la app Expo Go y Redshift Serverless: la app móvil NUNCA
se conecta directamente al DWH.

Endpoints (API Gateway HTTP, payload v2.0):
  GET  /alertas                 EESSs con meses_cobertura < umbral + anomalías RCF
  GET  /predicciones/{modelo}   predicciones filtradas (anemia|digemid|anomalias)
  GET  /simular                 simulación de escenario + recomendación Gemini
  POST /simular/alerta          simulación + email SES si hay EESSs críticos

Credenciales Redshift + SES + Gemini: Secrets Manager (minsa/dw-credentials,
env SECRET_ARN). Gemini se llama por REST (sin SDK google-generativeai, para
mantener el paquete de la Lambda liviano). psycopg2 llega vía layer.

Runtime: Python 3.11 · Handler: handler.lambda_handler
"""
from __future__ import annotations

import json
import math
import time
import os
import urllib.request
from datetime import datetime
from html import escape as _esc

import boto3

REGION = os.getenv("APP_REGION", os.getenv("AWS_DEFAULT_REGION", "us-east-1"))
SECRET_ID = os.getenv("SECRET_ARN", "minsa/dw-credentials")
UMBRAL_MESES = float(os.getenv("DIGEMID_UMBRAL_MESES", "2"))
ANOMALY_THRESHOLD = float(os.getenv("ANOMALY_SCORE_THRESHOLD", "0.1"))
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

_SECRET_CACHE: dict | None = None
_CONN = None


def jlog(message, **kw):
    print(json.dumps({"timestamp": datetime.utcnow().isoformat() + "Z",
                      "source": "MOBILE-API", "message": message, **kw},
                     ensure_ascii=False, default=str), flush=True)


# ── Infraestructura ────────────────────────────────────────────────────────────

def _secret() -> dict:
    global _SECRET_CACHE
    if _SECRET_CACHE is None and os.getenv("DEPLOY_TARGET", "aws").lower() == "private":
        # Nube privada: no hay Secrets Manager; las mismas claves llegan por entorno
        # (inyectadas por docker compose / Kubernetes Secret).
        _SECRET_CACHE = {k: os.getenv(k, "") for k in (
            "REDSHIFT_HOST", "REDSHIFT_PORT", "REDSHIFT_DB", "REDSHIFT_USER",
            "REDSHIFT_PASSWORD", "GEMINI_API_KEY", "SES_SENDER", "SES_RECIPIENT")}
    if _SECRET_CACHE is None:
        sm = boto3.client("secretsmanager", region_name=REGION)
        _SECRET_CACHE = json.loads(sm.get_secret_value(SecretId=SECRET_ID)["SecretString"])
    return _SECRET_CACHE


def _conn():
    """Conexión psycopg2 a Redshift, reutilizada entre invocaciones calientes."""
    global _CONN
    import psycopg2
    if _CONN is None or _CONN.closed:
        s = _secret()
        _CONN = psycopg2.connect(
            host=s["REDSHIFT_HOST"], port=int(s.get("REDSHIFT_PORT", 5439)),
            dbname=s["REDSHIFT_DB"], user=s["REDSHIFT_USER"],
            password=s["REDSHIFT_PASSWORD"], connect_timeout=18)
        _CONN.autocommit = True
    return _CONN


class DatabaseUnavailable(RuntimeError):
    """Conexión interrumpida o almacén reanudándose."""


def _query(sql: str, params=None) -> list[dict]:
    global _CONN
    import psycopg2
    try:
        with _conn().cursor() as cur:
            cur.execute(sql, params or ())
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
    except (psycopg2.OperationalError, psycopg2.InterfaceError) as exc:
        if _CONN is not None:
            _CONN.close()
            _CONN = None
        raise DatabaseUnavailable from exc


MAX_DEPARTAMENTO = 80


def _like(texto: str) -> str:
    """Patron LIKE a partir de texto del USUARIO: escapa \\, % y _. Sin esto, `%` coincidia con todo y `_` con
    cualquier caracter, y el parametro permitia recorrer la tabla entera en vez de filtrar por un departamento."""
    return "%" + texto.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _numero(valor, nombre: str) -> float:
    """Convierte a float finito o lanza ValueError con un mensaje SEGURO (es nuestro, no de una excepcion interna)."""
    try:
        x = float(valor)
    except (TypeError, ValueError):
        raise ValueError(f"'{nombre}' debe ser un numero") from None
    if not math.isfinite(x):
        raise ValueError(f"'{nombre}' debe ser un numero finito")
    return x


def _resp(status: int, body) -> dict:
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json",
                    "Access-Control-Allow-Origin": "*"},
        "body": json.dumps(body, ensure_ascii=False, default=str),
    }


def _nivel(meses) -> str:
    """Semáforo: rojo < umbral, amarillo umbral..4, verde > 4."""
    if meses is None:
        return "amarillo"
    m = float(meses)
    if m < UMBRAL_MESES:
        return "rojo"
    return "amarillo" if m <= 4 else "verde"


# ── Gemini (REST, sin SDK) ─────────────────────────────────────────────────────

def _gemini_key() -> str:
    return os.getenv("GEMINI_API_KEY") or _secret().get("GEMINI_API_KEY", "")


def gemini_recomendar(escenario: dict, criticos: list[dict], timeout: float = 12) -> str:
    key = _gemini_key()
    if not key:
        return ("(Gemini no configurado: define GEMINI_API_KEY en el secret o en "
                "las variables de la Lambda para recibir recomendaciones de IA.)")
    listado = "\n".join(
        f"- {c['establecimiento']} ({c['departamento']}): "
        f"{c['meses_cobertura_sim']:.1f} meses de cobertura simulados"
        for c in criticos[:15]) or "- (ninguno)"
    prompt = f"""Eres un analista de salud pública del MINSA (Ministerio de Salud del Perú).
Analiza este ESCENARIO SIMULADO (no son datos reales, es una proyección):

Departamento: {escenario['departamento']}
Reducción de stock simulada: {escenario['reduccion_stock']}%
Incremento de casos de anemia severa simulado: {escenario['incremento_anemia']}%
Umbral crítico de cobertura: {UMBRAL_MESES} meses
Establecimientos que entrarían en zona crítica: {len(criticos)}

EESSs críticos (proyección):
{listado}

Responde en español, como analista del MINSA, con:
1) Evaluación breve del riesgo del escenario.
2) 3 a 5 recomendaciones específicas y accionables (redistribución de stock,
   compras de emergencia, priorización de EESSs, coordinación con DIRESA).
Sé detallado y exhaustivo con los números del escenario."""

    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{GEMINI_MODEL}:generateContent")
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.4, "maxOutputTokens": 8192},
    }).encode("utf-8")
    req = urllib.request.Request(url, data=payload,
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 -- URL https de host fijo (googleapis), sin entrada del usuario
            doc = json.loads(r.read().decode("utf-8"))
        return doc["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception as exc:  # noqa: BLE001
        jlog("Error llamando a Gemini", error=type(exc).__name__)
        return "Recomendación de Gemini no disponible. Se conservan los resultados del escenario."


# ── Lógica de negocio ──────────────────────────────────────────────────────────

MAX_EESS = 150             # cuántos establecimientos viajan en el payload

_TIENE_MED: set | None = None


def _cols_pred_cobertura() -> set:
    """Columnas presentes en pred_cobertura (cacheado entre invocaciones calientes).

    La Lambda se despliega antes de que corra el DAG de inferencia, que es quien
    aplica la migración (medicamento + riesgo_pred). Sin esto, la API daría 500 en
    esa ventana; con esto, degrada con gracia y se adapta al esquema que haya.
    """
    global _TIENE_MED
    if _TIENE_MED is None:
        filas = _query("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'pred_cobertura'
        """)
        _TIENE_MED = {r["column_name"] for r in filas}
        jlog("Esquema de pred_cobertura",
             con_medicamento="nombre_med" in _TIENE_MED,
             con_riesgo="riesgo_pred" in _TIENE_MED)
    return _TIENE_MED


def get_alertas() -> dict:
    """Alertas AGRUPADAS POR ESTABLECIMIENTO, con sus medicamentos dentro.

    Antes se devolvía una lista plana de 7.220 alertas — pero solo hay 3.032
    establecimientos, así que un mismo EESS aparecía ~8 veces seguidas con cifras
    distintas y sin decir de qué medicamento hablaba cada fila (pred_cobertura ni
    siquiera guardaba el medicamento). Para un ejecutivo eso era ruido: no se podía
    saber qué reponer ni dónde.

    Ahora cada elemento es UN establecimiento, con la lista de medicamentos que se
    le están agotando. Los totales siguen siendo COUNT(*) reales sobre la tabla.

    `es_anomalia` ya es la decisión del modelo (umbral derivado del percentil 99 en
    el entrenamiento): no se re-filtra aquí con un segundo umbral del entorno.
    """
    cols = _cols_pred_cobertura()
    hay_riesgo = "riesgo_pred" in cols

    # Un medicamento está "en alerta" según el MODELO de riesgo (indicador_pred =
    # 'critico', que ya aplica el umbral del entrenamiento). Antes de que corra la
    # inferencia nueva, se degrada a "cobertura actual < umbral".
    filtro = "indicador_pred = 'critico'" if hay_riesgo else "meses_cobertura_pred < %s"
    filtro_args = () if hay_riesgo else (UMBRAL_MESES,)
    # Clave de ordenación: mayor riesgo primero; en el modo viejo, menor cobertura.
    orden_eess = "MAX(riesgo_pred) DESC" if hay_riesgo else "MIN(meses_cobertura_pred) ASC"
    metrica_eess = "MAX(riesgo_pred) AS peor" if hay_riesgo else "MIN(meses_cobertura_pred) AS peor"

    totales = _query(f"""
        SELECT (SELECT COUNT(*) FROM pred_cobertura WHERE {filtro})                    AS n_alertas,
               (SELECT COUNT(DISTINCT codigo_renipress) FROM pred_cobertura
                 WHERE {filtro})                                                       AS n_eess,
               (SELECT COUNT(*) FROM pred_anomalias WHERE es_anomalia = TRUE)          AS n_anomalias
    """, filtro_args + filtro_args)[0]
    n_alertas = int(totales["n_alertas"])
    n_eess = int(totales["n_eess"])
    n_anomalias = int(totales["n_anomalias"])

    # 1) Los establecimientos MÁS críticos (por su peor medicamento).
    top = _query(f"""
        SELECT codigo_renipress, {metrica_eess}
        FROM pred_cobertura
        WHERE {filtro}
        GROUP BY codigo_renipress
        ORDER BY {orden_eess}
        LIMIT %s
    """, filtro_args + (MAX_EESS,))
    codigos = [r["codigo_renipress"] for r in top]
    if not codigos:
        return {"umbral_meses": UMBRAL_MESES, "establecimientos": [],
                "total_establecimientos": 0, "total_alertas": 0,
                "total_stock": 0, "total_anomalias": n_anomalias, "mostrados": 0}

    marcadores = ",".join(["%s"] * len(codigos))
    cols_med = ("codigo_med, nombre_med, categoria_med"
                if "nombre_med" in cols
                else "NULL AS codigo_med, NULL AS nombre_med, NULL AS categoria_med")
    col_riesgo = "riesgo_pred" if hay_riesgo else "NULL AS riesgo_pred"
    orden_med = "riesgo_pred DESC" if hay_riesgo else "meses_cobertura_pred ASC"

    # 2) TODOS los medicamentos en alerta de esos establecimientos.
    meds = _query(f"""
        SELECT codigo_renipress, establecimiento, departamento, periodo,
               {cols_med}, meses_cobertura_pred, {col_riesgo}
        FROM pred_cobertura
        WHERE {filtro} AND codigo_renipress IN ({marcadores})
        ORDER BY {orden_med}
    """, filtro_args + tuple(codigos))

    # 3) Sus anomalías de stock, si las tienen.
    anoms = _query(f"""
        SELECT codigo_renipress, codigo_med, anomaly_score
        FROM pred_anomalias
        WHERE es_anomalia = TRUE AND codigo_renipress IN ({marcadores})
    """, tuple(codigos))
    anom_por_eess: dict = {}
    for a in anoms:
        anom_por_eess.setdefault(a["codigo_renipress"], []).append(a)

    # 4) Armar una tarjeta por establecimiento.
    eess: dict = {}
    for m in meds:
        cod = m["codigo_renipress"]
        e = eess.setdefault(cod, {
            "codigo_renipress": cod,
            "establecimiento": m["establecimiento"],
            "departamento": m["departamento"],
            "periodo": m["periodo"],
            "medicamentos": [],
            "n_anomalias": len(anom_por_eess.get(cod, [])),
        })
        e["medicamentos"].append({
            "codigo_med": m["codigo_med"],
            "nombre_med": m["nombre_med"],
            "categoria_med": m["categoria_med"],
            "meses_cobertura_actual": m["meses_cobertura_pred"],
            "riesgo": float(m["riesgo_pred"]) if m.get("riesgo_pred") is not None else None,
            "nivel": _nivel(m["meses_cobertura_pred"]),
        })

    salida = []
    for e in eess.values():
        riesgos = [m["riesgo"] for m in e["medicamentos"] if m["riesgo"] is not None]
        e["riesgo_max"] = round(max(riesgos), 4) if riesgos else None
        coberturas = [float(m["meses_cobertura_actual"]) for m in e["medicamentos"]
                      if m["meses_cobertura_actual"] is not None]
        e["meses_cobertura_min"] = round(min(coberturas), 2) if coberturas else None
        e["n_medicamentos"] = len(e["medicamentos"])
        e["nivel"] = "rojo"      # todos estos están en alerta por definición
        salida.append(e)
    # Mayor riesgo primero (o menor cobertura, en modo degradado).
    salida.sort(key=lambda x: (-(x["riesgo_max"] or 0), x["meses_cobertura_min"] is None,
                               x["meses_cobertura_min"]))

    return {
        "umbral_meses": UMBRAL_MESES,
        "anomaly_threshold": ANOMALY_THRESHOLD,
        "modo": "riesgo" if hay_riesgo else "cobertura_actual",
        # Conteos REALES sobre toda la tabla, no el tamaño del payload.
        "total_establecimientos": n_eess,
        "total_alertas": n_alertas,
        "total_stock": n_alertas,
        "total_anomalias": n_anomalias,
        "mostrados": len(salida),
        "establecimientos": salida,
    }


_MODELO_MAP = {"anemia": "pred_anemia",
               "digemid": "pred_cobertura",
               "anomalias": "pred_anomalias"}


def get_periodos() -> dict:
    rows = _query("""
        SELECT DISTINCT periodo FROM (
            SELECT periodo FROM pred_anemia
            UNION
            SELECT periodo FROM pred_cobertura
            UNION
            SELECT periodo FROM pred_anomalias
        ) AS periodos WHERE periodo IS NOT NULL ORDER BY periodo DESC
    """)
    return {"periodos": [r["periodo"] for r in rows]}


def get_predicciones(modelo: str, region: str | None, periodo: str | None) -> dict:
    tabla = _MODELO_MAP.get(modelo)
    if not tabla:
        return {"error": f"modelo inválido '{modelo}' — usar {list(_MODELO_MAP)}"}
    
    if tabla == "pred_anemia":
        sql = """
            SELECT p.codigo_renipress, p.establecimiento, p.departamento, p.periodo,
                   p.prediccion, p.probabilidad AS score, p.version,
                   e.latitud, e.longitud
            FROM pred_anemia p
            LEFT JOIN dim_establecimiento e ON e.codigo_renipress = NULLIF(LTRIM(TRIM(p.codigo_renipress), '0'), '')
            WHERE 1=1
        """
        order_by = "p.probabilidad DESC NULLS LAST"
    elif tabla == "pred_cobertura":
        # riesgo_pred es la salida real del modelo; se pide solo si la migración ya
        # corrió, para que el endpoint funcione también en la ventana previa.
        hay_riesgo = "riesgo_pred" in _cols_pred_cobertura()
        col_riesgo = "p.riesgo_pred AS score" if hay_riesgo else "NULL AS score"
        col_med = ("p.nombre_med AS codigo_med"
                   if "nombre_med" in _cols_pred_cobertura() else "NULL AS codigo_med")
        sql = f"""
            SELECT p.codigo_renipress, p.establecimiento, p.departamento, p.periodo,
                   p.indicador_pred AS prediccion, p.meses_cobertura_pred,
                   {col_riesgo}, {col_med}, p.version,
                   e.latitud, e.longitud
            FROM pred_cobertura p
            LEFT JOIN dim_establecimiento e ON e.codigo_renipress = NULLIF(LTRIM(TRIM(p.codigo_renipress), '0'), '')
            WHERE 1=1
        """
        order_by = ("p.riesgo_pred DESC NULLS LAST" if hay_riesgo
                    else "p.meses_cobertura_pred ASC NULLS LAST")
    else:  # pred_anomalias
        sql = """
            SELECT p.codigo_renipress, p.establecimiento, p.departamento, p.periodo,
                   CASE WHEN p.es_anomalia THEN 'anomalia' ELSE 'normal' END AS prediccion, 
                   p.anomaly_score AS score, p.version, p.codigo_med,
                   e.latitud, e.longitud
            FROM pred_anomalias p
            LEFT JOIN dim_establecimiento e ON e.codigo_renipress = NULLIF(LTRIM(TRIM(p.codigo_renipress), '0'), '')
            WHERE p.es_anomalia = TRUE
        """
        order_by = "p.anomaly_score DESC NULLS LAST"

    params: list = []
    if region and region != "(todos)":
        sql += " AND UPPER(p.departamento) LIKE UPPER(%s)"
        params.append(_like(str(region)[:MAX_DEPARTAMENTO]))
    if periodo and periodo != "(todos)":
        sql += " AND p.periodo = %s"
        params.append(periodo)
    sql += f" ORDER BY {order_by} LIMIT 300"
    
    rows = _query(sql, params)
    return {"modelo": modelo, "tabla": tabla, "total": len(rows),
            "predicciones": rows}


def simular(departamento: str, reduccion_stock: float, incremento_anemia: float, *, deadline=None) -> dict:
    """
    Simulación de escenario SIN modificar datos reales.
    Heurística documentada (misma que Streamlit, sin llamar a SageMaker):
      meses_cobertura_sim = meses_cobertura * (1 - reduccion_stock/100)
    Un EESS entra en zona crítica si meses_cobertura_sim < DIGEMID_UMBRAL_MESES.
    incremento_anemia escala la magnitud del riesgo reportado a Gemini.
    """
    if deadline is None:
        deadline = time.monotonic() + 25
    reduccion = max(0.0, min(100.0, reduccion_stock)) / 100.0
    base = _query("""
        SELECT h.departamento, e.nombre AS establecimiento, e.codigo_renipress,
               AVG(h.meses_cobertura) AS meses_cobertura
        FROM hecho_stock_medicamento h
        JOIN dim_establecimiento e ON e.id_establecimiento = h.id_establecimiento
        JOIN dim_tiempo t ON t.id_tiempo = h.id_tiempo
        WHERE t.fecha = (SELECT MAX(t2.fecha) FROM hecho_stock_medicamento h2
                         JOIN dim_tiempo t2 ON t2.id_tiempo = h2.id_tiempo)
          AND h.meses_cobertura IS NOT NULL
          AND UPPER(h.departamento) LIKE UPPER(%s)
        GROUP BY h.departamento, e.nombre, e.codigo_renipress
    """, (_like(departamento),))

    criticos = []
    for r in base:
        if r["meses_cobertura"] is None:
            continue
        sim = float(r["meses_cobertura"]) * (1 - reduccion)
        if sim < UMBRAL_MESES:
            criticos.append({
                "codigo_renipress": r["codigo_renipress"],
                "establecimiento": r["establecimiento"],
                "departamento": r["departamento"],
                "meses_cobertura_actual": round(float(r["meses_cobertura"]), 2),
                "meses_cobertura_sim": round(sim, 2),
                "nivel": _nivel(sim),
            })
    criticos.sort(key=lambda c: c["meses_cobertura_sim"])

    escenario = {"departamento": departamento,
                 "reduccion_stock": round(reduccion * 100, 1),
                 "incremento_anemia": round(incremento_anemia, 1)}
    disponible = deadline - time.monotonic()
    if not base:
        recomendacion = "Sin datos de cobertura para el departamento en el último mes disponible."
    elif disponible < 3:
        recomendacion = "Se completó la simulación sin IA por el tiempo de respuesta del almacén."
    else:
        recomendacion = gemini_recomendar(escenario, criticos, timeout=min(12, disponible))
    return {"escenario": escenario, "umbral_meses": UMBRAL_MESES,
            "eess_evaluados": len(base), "eess_criticos": len(criticos),
            "criticos": criticos[:50], "recomendacion_gemini": recomendacion}


def _md_a_html(texto: str) -> str:
    """Convierte el Markdown de Gemini (###, **, listas) en HTML para el email.

    Antes se hacía solo `.replace("\\n", "<br>")`, así que los ** y ### de Gemini
    llegaban crudos al correo. Aquí se traducen a etiquetas HTML reales y se
    escapan los caracteres especiales para no romper el HTML del mensaje.
    """
    import html
    import re

    t = (texto or "").strip()
    # Quita el envoltorio ```markdown ... ``` que Gemini a veces añade.
    m = re.match(r"^```(?:markdown|md)?\s*\n(.*)\n```$", t, re.DOTALL)
    if m:
        t = m.group(1).strip()

    partes: list[str] = []
    vinetas: list[str] = []

    def _cerrar():
        if vinetas:
            partes.append("<ul style='margin:6px 0;padding-left:20px'>"
                          + "".join(f"<li>{v}</li>" for v in vinetas) + "</ul>")
            vinetas.clear()

    def _inline(s: str) -> str:
        s = html.escape(s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
        s = re.sub(r"__(.+?)__", r"<strong>\1</strong>", s)
        s = re.sub(r"(?<!\*)\*(?!\*)([^*]+)\*(?!\*)", r"<em>\1</em>", s)
        return s.replace("*", "")

    for cruda in t.split("\n"):
        linea = cruda.strip()
        if not linea:
            _cerrar()
            continue
        if linea.startswith("---"):
            _cerrar()
            partes.append("<hr style='border:none;border-top:1px solid #eee;margin:10px 0'>")
            continue
        h = re.match(r"^(#{1,6})\s+(.*)$", linea)
        if h:
            _cerrar()
            partes.append(f"<h4 style='color:#003366;margin:12px 0 4px'>{_inline(h.group(2))}</h4>")
            continue
        vin = re.match(r"^[-*•]\s+(.*)$", linea)
        if vin:
            vinetas.append(_inline(vin.group(1)))
            continue
        num = re.match(r"^(\d+[.)])\s+(.*)$", linea)
        if num:
            _cerrar()
            partes.append(f"<p style='margin:4px 0'><strong>{num.group(1)}</strong> {_inline(num.group(2))}</p>")
            continue
        _cerrar()
        partes.append(f"<p style='margin:6px 0'>{_inline(linea)}</p>")
    _cerrar()
    return "".join(partes)


def enviar_alerta_email(resultado: dict) -> dict:
    """Email HTML institucional (azul MINSA #003366) vía SES con el escenario."""
    s = _secret()
    sender = s.get("SES_SENDER", os.getenv("SES_SENDER", ""))
    recipient = s.get("SES_RECIPIENT", os.getenv("SES_RECIPIENT", ""))
    esc = resultado["escenario"]
    filas = "".join(
        f"<tr><td style='padding:8px;border-bottom:1px solid #eee'>{_esc(str(c['establecimiento']))}</td>"
        f"<td style='padding:8px;border-bottom:1px solid #eee'>{_esc(str(c['departamento']))}</td>"
        f"<td style='padding:8px;border-bottom:1px solid #eee'>{_esc(str(c['meses_cobertura_actual']))}</td>"
        f"<td style='padding:8px;border-bottom:1px solid #eee;color:#d9534f'>"
        f"<b>{_esc(str(c['meses_cobertura_sim']))}</b></td></tr>"
        for c in resultado["criticos"][:20])
    reco = _md_a_html(resultado["recomendacion_gemini"])
    html = f"""<!DOCTYPE html><html><body style="font-family:'Segoe UI',sans-serif;
      color:#333;background:#f4f6f9;margin:0;padding:20px">
    <div style="max-width:640px;margin:auto;background:#fff;border-radius:8px;
                overflow:hidden;box-shadow:0 4px 10px rgba(0,0,0,.08);
                border-top:5px solid #d9534f">
      <div style="background:#003366;color:#fff;padding:20px;text-align:center">
        <h1 style="margin:0;font-size:20px">MINSA — SIMULADOR DE ESCENARIOS</h1></div>
      <div style="padding:25px">
        <div style="display:inline-block;background:#f2dede;color:#a94442;
                    padding:6px 12px;border-radius:4px;font-weight:bold">
          ⚠️ {resultado['eess_criticos']} EESS EN ZONA CRÍTICA (SIMULACIÓN)</div>
        <p><b>Escenario simulado</b> — Departamento: {_esc(str(esc['departamento']))} ·
           Reducción de stock: {_esc(str(esc['reduccion_stock']))}% ·
           Incremento anemia severa: {_esc(str(esc['incremento_anemia']))}% ·
           Umbral: {_esc(str(resultado['umbral_meses']))} meses.</p>
        <table style="width:100%;border-collapse:collapse">
          <tr style="background:#f8f9fa">
            <th style="padding:8px;text-align:left">EESS</th>
            <th style="padding:8px;text-align:left">Departamento</th>
            <th style="padding:8px;text-align:left">Meses (actual)</th>
            <th style="padding:8px;text-align:left">Meses (simulado)</th></tr>
          {filas}</table>
        <h3 style="color:#003366;margin-top:22px">Recomendación del analista IA</h3>
        <div style="background:#f8f9fa;border-left:5px solid #003366;
                    padding:15px;border-radius:5px;line-height:1.5">{reco}</div>
      </div>
      <div style="background:#f8f9fa;text-align:center;padding:15px;font-size:12px;
                  color:#777">Mensaje automático del simulador MINSA (datos simulados,
                  no reales). © {datetime.utcnow().year} Ministerio de Salud.</div>
    </div></body></html>"""

    resp = boto3.client("ses", region_name=REGION).send_email(
        Source=sender, Destination={"ToAddresses": [recipient]},
        Message={"Subject": {"Data": f"🚨 [SIMULACIÓN] {resultado['eess_criticos']} EESS "
                                     f"críticos en {esc['departamento']}",
                             "Charset": "UTF-8"},
                 "Body": {"Html": {"Data": html, "Charset": "UTF-8"}}})
    jlog("Alerta SES enviada", message_id=resp["MessageId"], to=recipient)
    return {"email_enviado": True, "message_id": resp["MessageId"],
            "destinatario": recipient}


# ── Router ─────────────────────────────────────────────────────────────────────

def lambda_handler(event, context):
    route = event.get("routeKey", "")
    qs = event.get("queryStringParameters") or {}
    path_params = event.get("pathParameters") or {}
    jlog("Request", route=route, qs_keys=sorted(qs))          # solo los NOMBRES de los parametros, no sus valores

    try:
        if route == "GET /alertas":
            return _resp(200, get_alertas())

        if route == "GET /periodos":
            return _resp(200, get_periodos())

        if route == "GET /predicciones/{modelo}":
            out = get_predicciones(path_params.get("modelo", ""), qs.get("region"), qs.get("periodo"))
            return _resp(400 if "error" in out else 200, out)

        if route in ("GET /simular", "POST /simular/alerta"):
            if route.startswith("POST"):
                try:
                    body = json.loads(event.get("body") or "{}")
                except ValueError:
                    return _resp(400, {"error": "el cuerpo debe ser JSON valido"})
                if not isinstance(body, dict):
                    return _resp(400, {"error": "el cuerpo debe ser un objeto JSON"})
                # Solo se confía en la identidad validada por API Gateway.
                auth = (event.get("requestContext") or {}).get("authorizer") or {}
                claims = (auth.get("jwt") or {}).get("claims") or {}
                iam = auth.get("iam") or {}
                if not claims.get("sub") and not iam.get("userArn"):
                    return _resp(401, {"error": "Se requiere autenticación para enviar alertas"})
                params = {**body, **qs}
            else:
                params = qs
            departamento = str(params.get("departamento", "")).strip()
            if not departamento:
                return _resp(400, {"error": "parámetro 'departamento' requerido"})
            if len(departamento) > MAX_DEPARTAMENTO:
                return _resp(400, {"error": f"'departamento' no puede superar {MAX_DEPARTAMENTO} caracteres"})
            try:
                reduccion = _numero(params.get("reduccion_stock", 0), "reduccion_stock")
                incremento = _numero(params.get("incremento_anemia", 0), "incremento_anemia")
            except ValueError as exc:                   # mensaje propio y seguro: antes un float("abc") era un 500
                return _resp(400, {"error": str(exc)})
            if not 0 <= reduccion <= 100 or not 0 <= incremento <= 200:
                return _resp(400, {"error": "Reducción fuera de 0–100 o incremento fuera de 0–200"})
            if context is None:
                resultado = simular(departamento, reduccion, incremento)
            else:
                reserva = 7 if route == "POST /simular/alerta" else 3
                plazo = min(29, context.get_remaining_time_in_millis() / 1000) - reserva
                resultado = simular(departamento, reduccion, incremento, deadline=time.monotonic() + plazo)

            if route == "POST /simular/alerta":
                if resultado["eess_criticos"] > 0:
                    resultado["alerta"] = enviar_alerta_email(resultado)
                else:
                    resultado["alerta"] = {"email_enviado": False,
                                           "motivo": "sin EESSs críticos en el escenario"}
            return _resp(200, resultado)

        return _resp(404, {"error": f"ruta no soportada: {route}"})
    except DatabaseUnavailable:
        return _resp(503, {"error": "Almacén temporalmente no disponible"})
    except Exception as exc:  # noqa: BLE001
        jlog("Error no controlado", error=str(exc), route=route)        # el detalle va al LOG...
        return _resp(500, {"error": "error interno"})                    # ...y nunca al cliente (host, esquema, SQL)
