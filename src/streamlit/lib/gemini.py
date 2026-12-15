"""
gemini.py — Cliente Gemini 2.5 Flash para el simulador de escenarios.

REGLA: Gemini SOLO se llama cuando el usuario hace clic en "Analizar con IA",
nunca automáticamente (respeta el free tier: 15 RPM / 1M tokens/día).

API key: variable GEMINI_API_KEY del .env (ver src/streamlit/README.md para
obtenerla en aistudio.google.com).
"""
from __future__ import annotations

import os
import re

MODEL_NAME = "gemini-2.5-flash"   # el más económico; suficiente para este caso


def gemini_disponible() -> bool:
    return bool(os.getenv("GEMINI_API_KEY"))


def _limpiar_markdown(texto: str) -> str:
    """Quita el envoltorio ```markdown ... ``` que Gemini a veces añade.

    st.markdown renderiza el Markdown bien, PERO si Gemini devuelve la respuesta
    dentro de un bloque de código (```markdown\\n### ...\\n```), st.markdown lo
    muestra como texto monoespaciado con los ### y ** crudos a la vista. Se
    despoja ese envoltorio para que el contenido se renderice de verdad.
    """
    t = (texto or "").strip()
    # ```markdown\n...\n```  o  ```\n...\n```
    m = re.match(r"^```(?:markdown|md)?\s*\n(.*)\n```$", t, re.DOTALL)
    if m:
        t = m.group(1).strip()
    return t


def analizar_escenario(escenario: dict, criticos, predicciones_resumen: str) -> str:
    """
    Envía el escenario simulado a Gemini y devuelve la recomendación como
    analista de salud pública del MINSA (español, accionable).
    """
    if not gemini_disponible():
        return ("⚠️ GEMINI_API_KEY no configurada. Sigue los pasos de "
                "src/streamlit/README.md para obtenerla en aistudio.google.com "
                "y agrégala al .env del proyecto.")

    from google import genai
    from google.genai import types

    listado = "\n".join(
        f"- {r['establecimiento']} ({r['departamento']}): "
        f"{r['meses_cobertura']:.1f} meses ({r['meses_cobertura']*30:.0f} días) -> "
        f"{r['meses_cobertura_sim']:.1f} meses de cobertura simulada ({r['meses_cobertura_sim']*30:.0f} días)"
        for r in criticos[:20]) or "- (ninguno)"

    prompt = f"""Eres un analista de salud pública del Ministerio de Salud del Perú (MINSA).
Analiza el siguiente ESCENARIO SIMULADO (proyección hipotética, NO datos reales):

ESCENARIO:
- Ámbito: {escenario['ambito']}
- Reducción de stock simulada: {escenario['reduccion_stock']}%
- Incremento de casos de anemia severa simulado: {escenario['incremento_anemia']}%
- Umbral crítico de cobertura: {escenario['umbral_meses']} meses
- EESSs evaluados: {escenario['eess_evaluados']}
- EESSs que entrarían en zona crítica: {escenario['eess_criticos']}
- Casos de anemia severa proyectados: {escenario['casos_severa_sim']:.0f}
  (actuales: {escenario['casos_severa_actual']:.0f})

EESSs CRÍTICOS IDENTIFICADOS (actual -> simulado):
{listado}

PREDICCIONES ACTUALES DE LOS MODELOS ML:
{predicciones_resumen}

Responde en español como analista del MINSA con:
1) Evaluación breve del nivel de riesgo del escenario (2-3 líneas).
2) Entre 3 y 5 recomendaciones ESPECÍFICAS y ACCIONABLES (redistribución de
   stock entre EESSs, compras de emergencia vía CENARES, priorización de
   establecimientos, coordinación con DIRESA/GERESA, suplementación con hierro).
3) Qué indicador monitorear las próximas 4 semanas.
Usa los números concretos del escenario. Sé detallado y exhaustivo en tu análisis."""

    try:
        client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        resp = client.models.generate_content(
            model=MODEL_NAME,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.4,
                max_output_tokens=8192
            )
        )
        return _limpiar_markdown(resp.text)
    except Exception:  # noqa: BLE001
        return "❌ No se pudo generar el análisis. Revisa la conexión y la configuración de Gemini."


def generar_informe_predicciones(anemia_df, cobertura_df, anomalias_df) -> str:
    """
    Sintetiza los 3 tabs de Predicciones ML (anemia, cobertura DIGEMID,
    anomalías de stock) en un informe ejecutivo narrado en español, con
    hallazgos clave y recomendaciones accionables para un analista MINSA.
    """
    if not gemini_disponible():
        return ("⚠️ GEMINI_API_KEY no configurada. Sigue los pasos de "
                "src/streamlit/README.md para obtenerla en aistudio.google.com "
                "y agrégala al .env del proyecto.")

    from google import genai
    from google.genai import types

    # ── Resumen de anemia: top departamentos por atenciones en alto riesgo ──
    if not anemia_df.empty:
        alto = anemia_df[anemia_df["prediccion"].str.contains("Alto", case=False, na=False)]
        top_deptos_anemia = (alto.groupby("departamento").size()
                             .sort_values(ascending=False).head(5))
        resumen_anemia = "\n".join(
            f"- {dep}: {n} atenciones en alto riesgo" for dep, n in top_deptos_anemia.items()
        ) or "- (sin atenciones en alto riesgo en el periodo)"
        total_anemia = len(anemia_df)
    else:
        resumen_anemia = "- (sin predicciones de anemia cargadas)"
        total_anemia = 0

    # ── Resumen de cobertura: medicamentos con mayor riesgo de desabastecimiento ──
    if not cobertura_df.empty:
        criticos = cobertura_df[cobertura_df["indicador_pred"].str.contains("critico", case=False, na=False)]
        tiene_riesgo = "riesgo_pred" in criticos.columns and criticos["riesgo_pred"].notna().any()
        top_criticos = (criticos.sort_values("riesgo_pred", ascending=False)
                        if tiene_riesgo else criticos.sort_values("meses_cobertura_pred")).head(5)

        def _linea(r):
            med = f" — {r['nombre_med']}" if r.get("nombre_med") else ""
            if tiene_riesgo and r.get("riesgo_pred") is not None:
                return (f"- {r['establecimiento']} ({r['departamento']}){med}: "
                        f"{float(r['riesgo_pred']) * 100:.0f}% de riesgo de desabastecimiento")
            return (f"- {r['establecimiento']} ({r['departamento']}){med}: "
                    f"{r['meses_cobertura_pred']:.1f} meses de cobertura actual")

        resumen_cobertura = "\n".join(_linea(r) for _, r in top_criticos.iterrows()) \
            or "- (sin medicamentos en riesgo)"
        total_criticos = len(criticos)
    else:
        resumen_cobertura = "- (sin predicciones de cobertura cargadas)"
        total_criticos = 0

    # ── Resumen de anomalías: conteo por departamento ──
    if not anomalias_df.empty:
        top_deptos_anom = (anomalias_df.groupby("departamento").size()
                           .sort_values(ascending=False).head(5))
        resumen_anomalias = "\n".join(
            f"- {dep}: {n} anomalías detectadas" for dep, n in top_deptos_anom.items()
        )
        total_anomalias = len(anomalias_df)
    else:
        resumen_anomalias = "- (sin anomalías detectadas en el periodo)"
        total_anomalias = 0

    prompt = f"""Eres un analista de salud pública del Ministerio de Salud del Perú (MINSA).
Redacta un INFORME EJECUTIVO en español a partir de las predicciones de los
3 modelos de Machine Learning del pipeline (datos reales, no simulados):

1) RIESGO DE ANEMIA (HistGradientBoosting, sin hemoglobina) — {total_anemia} predicciones.
Modelo de tamizaje: estima la probabilidad de anemia ANTES de la prueba de
hemoglobina, para priorizar a quién tamizar. Los niveles son relativos a la corrida.
Top departamentos por atenciones en alto riesgo:
{resumen_anemia}

2) RIESGO DE DESABASTECIMIENTO DIGEMID (HistGradientBoosting, clasificador) — {total_criticos} medicamentos en riesgo.
Predice la probabilidad de que cada medicamento caiga en desabastecimiento el mes
siguiente. Medicamentos con mayor riesgo:
{resumen_cobertura}

3) ANOMALÍAS DE STOCK (IsolationForest) — {total_anomalias} anomalías detectadas.
Departamentos con más anomalías:
{resumen_anomalias}

Estructura tu respuesta así:
1) Resumen ejecutivo (3-4 líneas, panorama general de riesgo).
2) Hallazgos clave por cada uno de los 3 modelos (bullets, con los números
   concretos de arriba).
3) Entre 4 y 6 recomendaciones ESPECÍFICAS y ACCIONABLES (redistribución de
   stock, campañas de hierro priorizadas, auditoría de establecimientos con
   anomalías, coordinación con DIRESA/GERESA).
4) Qué indicadores monitorear en las próximas 4 semanas.
Sé concreto, usa los números dados, evita generalidades."""

    try:
        client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        resp = client.models.generate_content(
            model=MODEL_NAME,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.3,
                max_output_tokens=8192
            )
        )
        return _limpiar_markdown(resp.text)
    except Exception:  # noqa: BLE001
        return "❌ No se pudo generar el análisis. Revisa la conexión y la configuración de Gemini."
