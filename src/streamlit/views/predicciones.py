"""Página 2 — Predicciones ML: tablas normalizadas + visualizaciones ejecutivas."""
from __future__ import annotations

import logging
from datetime import datetime

import pandas as pd
import plotly.express as px
import streamlit as st

from lib import redshift as rs
from lib.gemini import gemini_disponible, generar_informe_predicciones
from lib.pdf_report import generar_pdf

# Nunca se estiliza un DataFrame completo: pred_anemia tiene ~420k filas y
# Styler.apply(axis=1) sobre esa masa tarda 95 s y produce 260 MB de HTML, por
# encima del server.maxMessageSize de Streamlit (200 MB). El mensaje se descarta
# y TODO lo que el script escriba después —los otros tabs— nunca llega al
# navegador, sin lanzar excepción. El estilo va solo sobre los Top 10; la sábana
# completa se sirve como tabla plana (Arrow) + descarga CSV.
MAX_FILAS_TABLA = 1_000


def _style_anemia(row):
    color = ""
    nivel = str(row.get("Nivel de Riesgo", ""))
    if "Alto" in nivel:
        color = "background-color: #ffcccc; color: #8a0000;"
    elif "Bajo" in nivel:
        color = "background-color: #ccffcc; color: #004d00;"
    return [color] * len(row)


def _style_cobertura(val):
    try:
        m = float(val)
    except (TypeError, ValueError):
        return ""
    if m < rs.UMBRAL_MESES:
        return "background-color: #ffcccc; color: #8a0000; font-weight: bold;"
    if m <= 4:
        return "background-color: #fff3cd; color: #856404;"
    return "background-color: #d4edda; color: #155724;"


def _csv(df: pd.DataFrame) -> bytes:
    """CSV completo. Deliberadamente SIN @st.cache_data: cachear obligaría a
    Streamlit a hashear el DataFrame (421k filas) en cada rerun para construir la
    clave, aunque nadie pida el CSV. Solo se llama tras marcar la casilla."""
    return df.to_csv(index=False).encode("utf-8")


def _tabla_completa(df: pd.DataFrame, nombre: str, key: str) -> None:
    """Sábana de datos: tabla plana (sin Styler) recortada + CSV bajo demanda."""
    with st.expander(f"Ver sábana de datos completa ({len(df):,} filas)"):
        if len(df) > MAX_FILAS_TABLA:
            st.caption(f"Se muestran las primeras {MAX_FILAS_TABLA:,} de "
                       f"{len(df):,} filas. Marca la casilla para exportar todo.")
        st.dataframe(df.head(MAX_FILAS_TABLA), width="stretch", hide_index=True)

        # El CSV completo pesa ~20 MB y el cuerpo de un expander se ejecuta en
        # CADA render aunque esté cerrado. Ponerlo directo lo haría viajar por el
        # websocket siempre, sin que nadie lo pida — la misma clase de error que
        # dejaba las pestañas en blanco. Solo se materializa si se solicita.
        if st.checkbox("Preparar descarga CSV", key=f"chk_{key}"):
            st.download_button(
                f"📥 Descargar {nombre} ({len(df):,} filas)", data=_csv(df),
                file_name=f"{key}_{datetime.now():%Y%m%d_%H%M}.csv",
                mime="text/csv", width="stretch", key=f"dl_{key}")


def render():
    st.title("🤖 Predicciones ML Ejecutivas")

    periodos_db = rs.obtener_periodos_disponibles()
    opciones_periodo = ["(todos)"] + periodos_db
    periodo_sel = st.sidebar.selectbox("Filtro Global: Periodo", opciones_periodo)

    periodo_filtro = periodo_sel if periodo_sel != "(todos)" else None
    anemia = rs.pred_anemia_df(periodo=periodo_filtro)
    cobertura = rs.pred_cobertura_df(periodo=periodo_filtro)
    anom = rs.pred_anomalias_df(periodo=periodo_filtro)

    tab_anemia, tab_cobertura, tab_anomalias, tab_informe = st.tabs([
        "🩸 Riesgo de anemia",
        "💊 Cobertura DIGEMID",
        "⚠️ Anomalías de Stock",
        "📋 Informe Ejecutivo"
    ])

    # Los 4 tabs se ejecutan en una sola pasada del script (los tabs de Streamlit
    # no son perezosos), así que un fallo en uno arrastraba a todos los demás.
    # Cada tab se aísla para que como mucho se caiga él solo, y visiblemente.
    def _tab(contenedor, fn):
        with contenedor:
            try:
                fn()
            except Exception:                                    # noqa: BLE001
                st.error("Esta sección falló al renderizar. Las demás siguen operativas.")
                logging.exception("Error en la sección %s", fn.__name__)

    # ═══════════════════════════════════════════════════════════════════════
    # Tab 1: Anemia
    # ═══════════════════════════════════════════════════════════════════════
    def _render_anemia():
        st.info("El modelo estima el riesgo de anemia por atención sin usar hemoglobina. "
                "Los niveles se asignan con los percentiles 70 y 90 de toda la corrida. "
                "Los empates y filtros pueden cambiar las proporciones. "
                "El umbral de tamizaje se elige por separado en validación.")

        if anemia.empty:
            st.warning("Sin datos para el periodo seleccionado.")
            return

        deptos = ["(todos)"] + sorted(anemia["departamento"].dropna().unique().tolist())
        depto = st.selectbox("Departamento", deptos, key="anemia_depto")
        anemia_depto_sel = (anemia[anemia["departamento"] == depto]
                            if depto != "(todos)" else anemia)

        niveles = anemia_depto_sel["prediccion"].value_counts()
        for col, nivel in zip(st.columns(3), ("Alto riesgo", "Riesgo medio", "Bajo riesgo"), strict=True):
            col.metric(f"Atenciones · {nivel}", f"{niveles.get(nivel, 0):,}")
        st.caption("El filtro de departamento solo se aplica a esta pestaña.")
        anemia_view = anemia_depto_sel.rename(columns={
            "departamento": "Departamento",
            "establecimiento": "Establecimiento",
            "periodo": "Periodo",
            "prediccion": "Nivel de Riesgo",
            "probabilidad": "Probabilidad de Anemia",
        })[["Departamento", "Establecimiento", "Periodo", "Nivel de Riesgo",
            "Probabilidad de Anemia"]]

        st.subheader("🚨 Top 10 Atenciones con Mayor Riesgo de Anemia")
        top_10_anemia = anemia_view.sort_values(by="Probabilidad de Anemia",
                                                ascending=False).head(10)
        st.dataframe(top_10_anemia.style.apply(_style_anemia, axis=1)
                     .format({"Probabilidad de Anemia": "{:.1%}"}),
                     width="stretch", hide_index=True)

        st.subheader("Establecimientos con más atenciones en Alto riesgo")
        alto = anemia_depto_sel[anemia_depto_sel["prediccion"].str.contains(
            "Alto", case=False, na=False)]
        if alto.empty:
            st.success("No hay atenciones en Alto riesgo para el filtro seleccionado.")
        else:
            por_eess = (alto.groupby(["departamento", "establecimiento"])
                        .size().reset_index(name="Atenciones en Alto riesgo")
                        .sort_values("Atenciones en Alto riesgo", ascending=False)
                        .head(15))
            fig = px.bar(por_eess, x="Atenciones en Alto riesgo", y="establecimiento",
                         color="departamento", orientation="h",
                         labels={"establecimiento": "Establecimiento",
                                 "departamento": "Departamento"})
            fig.update_layout(height=460, margin=dict(l=0, r=0, t=20, b=0),
                              yaxis={"categoryorder": "total ascending"})
            st.plotly_chart(fig, width="stretch")

        _tabla_completa(anemia_view, "predicciones de riesgo de anemia", "anemia")

    # ═══════════════════════════════════════════════════════════════════════
    # Tab 2: Cobertura DIGEMID
    # ═══════════════════════════════════════════════════════════════════════
    def _render_cobertura():
        tiene_riesgo = "riesgo_pred" in cobertura.columns and cobertura["riesgo_pred"].notna().any()

        st.info("**Objetivo:** Anticipar qué medicamentos caerán en desabastecimiento "
                "el mes que viene, para reponer ANTES de que se agoten.\n\n"
                "👉 **Decisión Recomendada:** Priorizar la reposición y redistribución "
                "hacia los establecimientos con mayor probabilidad de quiebre de stock.")

        if tiene_riesgo:
            with st.expander("ℹ️ Cómo leer el riesgo de desabastecimiento"):
                st.markdown(
                    "El riesgo corresponde al mes pronosticado que figura en la tabla. "
                    "La cobertura se midió en el mes anterior. Cada alerta corresponde "
                    "a una combinación de establecimiento y medicamento.")

        if cobertura.empty:
            st.warning("Sin datos para el periodo seleccionado.")
            return

        # indicador_pred = 'critico' ya aplica el umbral de riesgo del entrenamiento.
        criticos = cobertura[cobertura["indicador_pred"].str.contains("critico", case=False, na=False)]

        # Grano: ESTABLECIMIENTO x MEDICAMENTO. Se distingue "establecimientos" de
        # "medicamentos" para no multiplicar la crisis por ~2.6.
        col1, col2, col3 = st.columns(3)
        col1.metric("🏥 Establecimientos en riesgo",
                    f"{criticos['codigo_renipress'].nunique():,}",
                    help="Establecimientos con al menos un medicamento en riesgo de "
                         "desabastecimiento el próximo mes.")
        col2.metric("💊 Medicamentos en riesgo", f"{len(criticos):,}",
                    help="Total de combinaciones establecimiento × medicamento en "
                         "riesgo. Un mismo EESS puede tener varios medicamentos.")
        en_riesgo = set(criticos["codigo_renipress"].dropna())
        sin_alertas = set(cobertura.loc[cobertura["indicador_pred"] == "ok",
                                        "codigo_renipress"].dropna()) - en_riesgo
        col3.metric("✅ EESS sin alertas", f"{len(sin_alertas):,}",
                    help="Establecimientos con registros OK y sin alertas en el filtro.")

        st.markdown("---")

        tiene_med = cobertura["nombre_med"].notna().any()
        if not tiene_med:
            st.info("Ejecuta `minsa_ml_infer_dag` para ver **qué medicamento** está en "
                    "riesgo en cada establecimiento (migración 05).")

        ren = {"departamento": "Departamento", "establecimiento": "Establecimiento",
               "nombre_med": "Medicamento", "categoria_med": "Categoría",
               "periodo": "Periodo", "meses_cobertura_pred": "Cobertura Actual (meses)",
               "riesgo_pred": "Riesgo", "indicador_pred": "Estado"}
        cob_view = cobertura.rename(columns=ren)

        if tiene_riesgo:
            st.subheader("🚨 Top 10 — Mayor riesgo de quiebre el próximo mes")
            base = ["Departamento", "Establecimiento"]
            base += ["Medicamento", "Categoría"] if tiene_med else []
            base += ["Periodo", "Riesgo", "Cobertura Actual (meses)"]
            top = cob_view.sort_values("Riesgo", ascending=False).head(10)[base]
            st.dataframe(top.style.map(_style_cobertura, subset=["Cobertura Actual (meses)"])
                         .format({"Riesgo": "{:.0%}", "Cobertura Actual (meses)": "{:.1f}"}),
                         width="stretch", hide_index=True)

            st.subheader("Establecimientos con más medicamentos en riesgo")
            por_eess = (criticos.groupby(["departamento", "establecimiento"])
                        .size().reset_index(name="Medicamentos en riesgo")
                        .sort_values("Medicamentos en riesgo", ascending=False).head(15))
            fig = px.bar(por_eess, x="Medicamentos en riesgo", y="establecimiento",
                         color="departamento", orientation="h",
                         labels={"establecimiento": "Establecimiento", "departamento": "Departamento"})
            fig.update_layout(height=460, margin=dict(l=0, r=0, t=20, b=0),
                              yaxis={"categoryorder": "total ascending"})
            st.plotly_chart(fig, width="stretch")
        else:
            # Modo degradado (antes de correr la inferencia nueva).
            st.subheader("🚨 Top 10 — Menor cobertura actual")
            base = ["Departamento", "Establecimiento"]
            base += ["Medicamento", "Categoría"] if tiene_med else []
            base += ["Periodo", "Cobertura Actual (meses)", "Estado"]
            top = cob_view.sort_values("Cobertura Actual (meses)", ascending=True).head(10)[base]
            st.dataframe(top.style.map(_style_cobertura, subset=["Cobertura Actual (meses)"])
                         .format({"Cobertura Actual (meses)": "{:.1f}"}),
                         width="stretch", hide_index=True)

        st.subheader("Resumen Regional")
        cob_dept = rs.cobertura_pred_por_departamento(periodo=periodo_filtro)
        if not cob_dept.empty and "riesgo_prom" in cob_dept.columns:
            cob_dept = cob_dept.rename(columns={
                "departamento": "Departamento",
                "riesgo_prom": "Riesgo Promedio",
                "n_en_riesgo": "Medicamentos en Riesgo",
                "n_eess": "Establecimientos",
            })
            st.dataframe(
                cob_dept[["Departamento", "Riesgo Promedio",
                          "Medicamentos en Riesgo", "Establecimientos"]]
                .style.format({"Riesgo Promedio": "{:.0%}"}),
                width="stretch", hide_index=True)
        elif not cob_dept.empty:
            cob_dept = cob_dept.rename(columns={
                "departamento": "Departamento",
                "meses_cobertura_prom": "Cobertura Actual (Promedio)",
                "meses_cobertura_min": "Cobertura Mínima",
                "n_predicciones": "Cant. Registros",
            })
            st.dataframe(
                cob_dept[["Departamento", "Cobertura Actual (Promedio)",
                          "Cobertura Mínima", "Cant. Registros"]]
                .style.map(_style_cobertura, subset=["Cobertura Actual (Promedio)"])
                .format({"Cobertura Actual (Promedio)": "{:.1f}", "Cobertura Mínima": "{:.1f}"}),
                width="stretch", hide_index=True)

        _tabla_completa(cob_view, "riesgo de cobertura", "cobertura")

    # ═══════════════════════════════════════════════════════════════════════
    # Tab 3: Anomalías de Stock
    # ═══════════════════════════════════════════════════════════════════════
    def _render_anomalias():
        st.info("**Objetivo:** Detectar automáticamente comportamientos inusuales en el reporte de inventario (posibles mermas no reportadas o picos anómalos).\n\n"
                "👉 **Decisión Recomendada:** Iniciar revisión técnica o auditoría inmediata en los establecimientos marcados.")

        if anom.empty:
            st.info("Sin alertas registradas para el periodo seleccionado.")
            return

        st.metric("⚠️ Total de Anomalías Detectadas", f"{len(anom):,}",
                  help="Registros de inventario estadísticamente inusuales (el ~1% "
                       "más extremo). Marca dónde revisar/auditar; no es una "
                       "acusación de irregularidad.")
        st.markdown("---")

        anom_view = anom.rename(columns={
            "departamento": "Departamento",
            "establecimiento": "Establecimiento",
            "codigo_med": "Código Medicamento",
            "periodo": "Periodo",
            "anomaly_score": "Índice de Riesgo Inusual",
        })[["Departamento", "Establecimiento", "Código Medicamento", "Periodo",
            "Índice de Riesgo Inusual"]]

        st.subheader("🚨 Top 10 Eventos Más Anómalos")
        top_10_anom = anom_view.sort_values(by="Índice de Riesgo Inusual", ascending=False).head(10)
        st.dataframe(top_10_anom.style
                     .format({"Índice de Riesgo Inusual": "{:.2f}"}),
                     width="stretch", hide_index=True)

        if periodo_sel == "(todos)" and len(periodos_db) > 1:
            st.subheader("Evolución Temporal de Anomalías")
            trend = anom.groupby("periodo").size().reset_index(name="Alertas").sort_values("periodo")
            fig_trend = px.line(trend, x="periodo", y="Alertas", markers=True,
                                labels={"periodo": "Periodo", "Alertas": "Cant. de Alertas Inusuales"})
            fig_trend.update_layout(height=350, margin=dict(l=0, r=0, t=20, b=0))
            st.plotly_chart(fig_trend, width="stretch")

        _tabla_completa(anom_view, "anomalías", "anomalias")

    # ═══════════════════════════════════════════════════════════════════════
    # Tab 4: Informe Ejecutivo (análisis narrado con IA + descarga en PDF)
    # ═══════════════════════════════════════════════════════════════════════
    def _render_informe():
        st.info("**Objetivo:** Consolidar los 3 modelos ML (anemia, cobertura DIGEMID, "
                "anomalías) en un informe narrado, descargable en PDF, para respaldar "
                "decisiones ejecutivas.")

        if not gemini_disponible():
            st.warning("GEMINI_API_KEY no configurada — el informe en PDF se puede "
                       "descargar igual, solo con KPIs y tablas (sin el análisis "
                       "narrado por IA). Ver src/streamlit/README.md.")

        if st.session_state.get("periodo_informe") != periodo_sel:
            st.session_state.pop("informe_predicciones", None)
            st.session_state["periodo_informe"] = periodo_sel
        generar = st.button("📄 Generar informe con IA",
                            disabled=not gemini_disponible(), width="stretch")
        if generar:
            with st.spinner("Generando informe ejecutivo con IA…"):
                st.session_state["informe_predicciones"] = generar_informe_predicciones(
                    anemia, cobertura, anom)

        informe_texto = st.session_state.get("informe_predicciones")
        if informe_texto and informe_texto.startswith("❌"):
            st.error(informe_texto)
            informe_texto = None
        elif informe_texto:
            st.markdown(informe_texto)
        else:
            st.caption("Pulsa **Generar informe con IA** para recibir el análisis "
                       "narrado (Gemini 2.5 Flash). Se llama a la API cuando lo pides; "
                       "el PDF se puede descargar sin necesidad de generarlo primero.")

        st.markdown("---")

        # KPIs consolidados para el PDF (independiente de si se generó el texto de
        # IA o no — el PDF siempre está disponible).
        kpis = {"Periodo": periodo_sel}
        if not anemia.empty:
            kpis["Predicciones de riesgo (total)"] = f"{len(anemia):,}"
            kpis["Atenciones en alto riesgo de anemia"] = (
                f"{anemia[anemia['prediccion'].str.contains('Alto', case=False, na=False)].shape[0]:,}")
        if not cobertura.empty:
            alerta = cobertura["indicador_pred"].eq("critico")
            kpis["EESS con alerta de stock"] = f"{cobertura.loc[alerta, 'codigo_renipress'].nunique():,}"
        if not anom.empty:
            kpis["Anomalías de stock detectadas"] = f"{len(anom):,}"

        tablas_top10: dict[str, pd.DataFrame] = {}
        if not anemia.empty:
            alto = anemia[anemia["prediccion"].str.contains("Alto", case=False, na=False)]
            if not alto.empty:
                tablas_top10["Top 10 — Alto riesgo de anemia"] = (
                    alto.sort_values("probabilidad", ascending=False).head(10)
                    [["departamento", "establecimiento", "periodo", "prediccion", "probabilidad"]]
                    .rename(columns={"departamento": "Departamento", "establecimiento": "Establecimiento",
                                     "periodo": "Periodo", "prediccion": "Nivel de Riesgo",
                                     "probabilidad": "Probabilidad"}))
        if not cobertura.empty:
            criticos = cobertura[cobertura["indicador_pred"].str.contains("critico", case=False, na=False)]
            if not criticos.empty:
                tiene_riesgo_pdf = "riesgo_pred" in criticos.columns and criticos["riesgo_pred"].notna().any()
                tiene_med_pdf = criticos["nombre_med"].notna().any()
                med_col = ["nombre_med"] if tiene_med_pdf else []
                if tiene_riesgo_pdf:
                    tabla = (criticos.sort_values("riesgo_pred", ascending=False).head(10)
                             [["departamento", "establecimiento"] + med_col + ["periodo", "riesgo_pred"]])
                    ren = {"departamento": "Departamento", "establecimiento": "Establecimiento",
                           "nombre_med": "Medicamento", "periodo": "Periodo", "riesgo_pred": "Riesgo"}
                    tabla = tabla.rename(columns=ren)
                    tabla["Riesgo"] = (tabla["Riesgo"].astype(float) * 100).round(0).astype(int).astype(str) + "%"
                    tablas_top10["Top 10 — Riesgo de Desabastecimiento"] = tabla
                else:
                    tablas_top10["Top 10 — Menor Cobertura Actual"] = (
                        criticos.sort_values("meses_cobertura_pred").head(10)
                        [["departamento", "establecimiento"] + med_col + ["periodo", "meses_cobertura_pred"]]
                        .rename(columns={"departamento": "Departamento", "establecimiento": "Establecimiento",
                                         "nombre_med": "Medicamento",
                                         "periodo": "Periodo", "meses_cobertura_pred": "Meses"}))
        if not anom.empty:
            tablas_top10["Top 10 — Anomalías"] = (
                anom.sort_values("anomaly_score", ascending=False).head(10)
                [["departamento", "establecimiento", "codigo_med", "periodo", "anomaly_score"]]
                .rename(columns={"departamento": "Departamento", "establecimiento": "Establecimiento",
                                 "codigo_med": "Medicamento", "periodo": "Periodo",
                                 "anomaly_score": "Score"}))

        pdf_bytes = generar_pdf(informe_texto, kpis, tablas_top10)
        st.download_button(
            "📥 Descargar informe en PDF", data=pdf_bytes,
            file_name=f"informe_minsa_{datetime.now():%Y%m%d_%H%M}.pdf",
            mime="application/pdf", width="stretch")

    _tab(tab_anemia, _render_anemia)
    _tab(tab_cobertura, _render_cobertura)
    _tab(tab_anomalias, _render_anomalias)
    _tab(tab_informe, _render_informe)
