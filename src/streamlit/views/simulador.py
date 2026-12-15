"""
Página 3 — Simulador de escenarios (la más importante).

Simula escenarios SIN modificar datos reales, con heurística local documentada
(lib/simulador.py — sin llamar a SageMaker). Gemini SOLO se invoca al hacer
clic en "Analizar con IA"; la respuesta se muestra en un panel tipo chat.
"""
from __future__ import annotations

import plotly.express as px
import streamlit as st

from lib import redshift as rs
from lib.gemini import analizar_escenario, gemini_disponible
from lib.simulador import simular_escenario


def _resumen_predicciones() -> str:
    """Contexto nacional de la corrida, independiente del escenario local."""
    partes = []
    try:
        cob = rs.cobertura_pred_por_departamento()
        if not cob.empty:
            peor = cob.iloc[0]
            if "riesgo_prom" in cob and cob["riesgo_prom"].notna().any():
                peor = cob.loc[cob["riesgo_prom"].idxmax()]
                partes.append(f"- DIGEMID nacional: {int(cob['n_en_riesgo'].sum())} alertas. "
                              f"Mayor riesgo medio en {peor['departamento']} ({peor['riesgo_prom']:.1%}).")
            elif "meses_cobertura_prom" in cob:
                partes.append(f"- Menor cobertura media en {peor['departamento']} "
                              f"({peor['meses_cobertura_prom']:.1f} meses).")
        partes.append(f"- Isolation Forest: {rs.total_anomalias()} anomalías de stock en la corrida.")
    except rs.ErrorConsulta:
        partes.append("- No se pudo consultar el contexto ML completo.")
    return "\n".join(partes)


def render():
    st.title("🎛️ Simulador de escenarios")
    st.caption("Simulación local sobre datos de Gold — **no** modifica datos "
               "reales ni llama a SageMaker. Heurística documentada en "
               "`src/streamlit/lib/simulador.py`.")

    # ── Controles ──
    with st.container(border=True):
        c1, c2 = st.columns(2)
        deptos = ["(todos)"] + rs.lista_departamentos_stock()
        ambito = c1.selectbox("Departamento / región (EESSs a evaluar)", deptos)
        c2.metric("Umbral crítico", f"{rs.UMBRAL_MESES:g} meses",
                  help="DIGEMID_UMBRAL_MESES")

        reduccion = st.slider("Reducción de stock (%)", 0, 100, 30, step=5)
        incremento = st.slider("Incremento de casos de anemia severa (%)",
                               0, 200, 0, step=10)
        activar = st.button("▶️ Activar simulación", type="primary",
                            width="stretch")

    parametros = {"ambito": ambito, "reduccion": reduccion, "incremento": incremento}
    if st.session_state.get("sim_meta") != parametros or activar:
        st.session_state.pop("sim", None)
        st.session_state.pop("gemini_respuesta", None)
    if activar:
        base = rs.stock_base_simulador(ambito)
        if base.empty:
            st.warning(f"No hay datos de stock base para {ambito}.")
            st.stop()

        st.info(
            "💡 **¿Qué significa la cobertura?** Es el tiempo que durará el inventario actual de medicamentos. "
            "Se calcula dividiendo el stock entre el consumo promedio mensual. "
            "Por ejemplo: **1.0 meses** = 30 días. **0.0 meses** = Stock completamente agotado (0 días)."
        )

        with st.spinner("Simulando heurística local..."):
            severa = rs.casos_severa_por_departamento()
        if ambito != "(todos)" and not severa.empty:
            mask = severa["departamento"].str.upper().eq(ambito.upper())
            casos_actual = float(severa.loc[mask, "casos_severa"].sum())
        else:
            casos_actual = float(severa["casos_severa"].sum()) if not severa.empty else 0.0

        st.session_state["sim"] = simular_escenario(base, casos_actual,
                                                    reduccion, incremento)
        st.session_state["sim_meta"] = parametros

    sim = st.session_state.get("sim")
    if not sim:
        st.info("Configura el escenario y pulsa **Activar simulación**.")
        return
    meta = st.session_state["sim_meta"]

    # ── Resultados ──
    col_res, col_ia = st.columns([3, 2])

    with col_res:
        st.subheader("Impacto del escenario")
        st.caption("Stock del último mes disponible y casos severos acumulados del histórico.")
        k1, k2, k3 = st.columns(3)
        k1.metric("EESSs evaluados", f"{sim['eess_evaluados']:,}")
        k2.metric("En zona crítica", f"{sim['eess_criticos']:,}",
                  f"+{sim['eess_nuevos_criticos']} nuevos", delta_color="inverse")
        k3.metric("Casos severa proyectados", f"{sim['casos_severa_sim']:,.0f}",
                  f"{sim['casos_severa_sim'] - sim['casos_severa_actual']:+,.0f}",
                  delta_color="inverse")

        det = sim["detalle"]
        fig = px.histogram(det, x="meses_cobertura_sim", nbins=40,
                           color_discrete_sequence=["#003366"])
        fig.add_vline(x=sim["umbral_meses"], line_dash="dash", line_color="#d9534f",
                      annotation_text=f"umbral {sim['umbral_meses']:g}m")
        fig.update_layout(height=280, margin=dict(l=0, r=0, t=10, b=0),
                          xaxis_title="Meses de cobertura simulados",
                          yaxis_title="EESSs")
        st.plotly_chart(fig, width="stretch")

        st.markdown("**EESSs que entrarían en zona crítica** 🔴")
        criticos_df = det[det["critico_sim"]][
            ["departamento", "establecimiento", "meses_cobertura",
             "meses_cobertura_sim", "critico_actual"]
        ].sort_values("meses_cobertura_sim").copy()
        
        # Calcular equivalencia en días
        criticos_df["días (actual)"] = (criticos_df["meses_cobertura"] * 30).round(0)
        criticos_df["días (simulado)"] = (criticos_df["meses_cobertura_sim"] * 30).round(0)
        
        criticos_df = criticos_df.rename(columns={
            "meses_cobertura": "meses (actual)",
            "meses_cobertura_sim": "meses (simulado)",
            "critico_actual": "ya era crítico"})
            
        # Reordenar columnas para que meses y días estén juntos
        cols = ["departamento", "establecimiento", "meses (actual)", "días (actual)", 
                "meses (simulado)", "días (simulado)", "ya era crítico"]
        criticos_df = criticos_df[cols]

        st.dataframe(criticos_df.round(2), width="stretch",
                     hide_index=True, height=300)

    # ── Panel lateral tipo chat con Gemini ──
    with col_ia:
        st.subheader("💬 Analista IA")
        if not gemini_disponible():
            st.warning("GEMINI_API_KEY no configurada — ver src/streamlit/README.md")

        analizar = st.button("✨ Analizar con IA", width="stretch",
                             disabled=not gemini_disponible())
        if analizar:
            escenario = {
                "ambito": meta["ambito"],
                "reduccion_stock": meta["reduccion"],
                "incremento_anemia": meta["incremento"],
                "umbral_meses": sim["umbral_meses"],
                "eess_evaluados": sim["eess_evaluados"],
                "eess_criticos": sim["eess_criticos"],
                "casos_severa_actual": sim["casos_severa_actual"],
                "casos_severa_sim": sim["casos_severa_sim"],
            }
            with st.spinner("Analizando escenario con IA…"):
                st.session_state["gemini_respuesta"] = analizar_escenario(
                    escenario, sim["criticos"], _resumen_predicciones())

        with st.chat_message("user"):
            st.markdown(
                f"Simulé **{meta['reduccion']}%** menos stock y "
                f"**+{meta['incremento']}%** de anemia severa en "
                f"**{meta['ambito']}**. ¿Qué recomiendas?")
        respuesta = st.session_state.get("gemini_respuesta")
        with st.chat_message("assistant"):
            if respuesta:
                st.markdown(respuesta)
            else:
                st.caption("Pulsa **Analizar con IA** para recibir la "
                           "recomendación del analista (Gemini 2.5 Flash). "
                           "Se llama a la API cuando lo pides.")
