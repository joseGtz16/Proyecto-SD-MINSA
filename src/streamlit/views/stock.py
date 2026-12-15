"""Página 4 — Stock de medicamentos: hecho_stock_medicamento con filtros."""
from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

from lib import redshift as rs


def render():
    st.title("💊 Stock de medicamentos (DIGEMID)")
    
    st.info(
        "💡 **Concepto de Cobertura:** Tiempo estimado que durará el inventario actual. "
        "Ej: **1.0 meses** = 30 días. **0.0 meses** = Totalmente desabastecido (0 días)."
    )

    # ── Filtros ──
    c1, c2, c3 = st.columns(3)
    depto = c1.selectbox("Departamento", ["(todos)"] + rs.lista_departamentos_stock())
    med = c2.selectbox("Medicamento", ["(todos)"] + rs.lista_medicamentos())
    periodo = c3.selectbox("Período (YYYYMM)", ["(todos)"] + rs.lista_periodos())

    df = rs.stock_medicamentos(depto, med, periodo)
    if df.empty:
        st.warning("Sin registros para esos filtros.")
        return

    resumen = rs.resumen_stock(depto, med, periodo)
    total = int(resumen["registros"])
    prom = resumen["promedio"]
    tasa = resumen["desabastecido"]
    k1, k2, k3 = st.columns(3)
    k1.metric("Registros", f"{total:,}")
    k2.metric("Cobertura promedio", "Sin datos" if pd.isna(prom) else
              f"{prom:.1f} meses ({round(prom * 30)} días)")
    k3.metric("% desabastecido", "Sin datos" if pd.isna(tasa) else f"{tasa:.2%}")
    if total > len(df):
        st.caption(f"Detalle de las {len(df):,} coberturas más bajas de {total:,} registros. "
                   "Los indicadores y el gráfico incluyen todos los registros filtrados.")

    df_show = df.copy()
    df_show["días_cobertura"] = (df_show["meses_cobertura"].astype(float) * 30).round(0)
    df_show = df_show.rename(columns={"meses_cobertura": "meses_cobertura (actual)", "días_cobertura": "días_cobertura (actual)"})
    
    # Reordenar para que meses y días estén juntos
    cols = list(df_show.columns)
    if "días_cobertura (actual)" in cols:
        cols.remove("días_cobertura (actual)")
        idx = cols.index("meses_cobertura (actual)")
        cols.insert(idx + 1, "días_cobertura (actual)")
    df_show = df_show[cols]

    st.dataframe(df_show, width="stretch", hide_index=True, height=340)

    # ── Disponibilidad promedio por categoría ──
    st.subheader("Cobertura promedio por categoría de medicamento")
    cat = rs.disponibilidad_por_categoria(depto, med, periodo)
    if cat["meses_cobertura_prom"].notna().any():
        cat = cat.copy()
        cat["pct_desabastecido"] = cat["pct_desabastecido"].astype(float)
        cat["meses_cobertura_prom"] = cat["meses_cobertura_prom"].astype(float)
        fig = px.bar(cat, x="categoria_med", y="meses_cobertura_prom",
                     color="pct_desabastecido", color_continuous_scale="Reds",
                     labels={"meses_cobertura_prom": "Meses de cobertura (prom)",
                             "categoria_med": "Categoría",
                             "pct_desabastecido": "% desab."})
        fig.add_hline(y=rs.UMBRAL_MESES, line_dash="dash", line_color="#d9534f",
                      annotation_text=f"umbral {rs.UMBRAL_MESES:g}m")
        fig.update_layout(height=360, margin=dict(l=0, r=0, t=10, b=0))
        st.plotly_chart(fig, width="stretch")

    # ── Alertas bajo el umbral ──
    st.subheader(f"⚠️ Alertas: cobertura < {rs.UMBRAL_MESES:g} meses")
    alertas = df[df["meses_cobertura"].astype(float) < rs.UMBRAL_MESES]
    if pd.isna(prom):
        st.info("Sin cobertura registrada para evaluar alertas.")
    elif alertas.empty:
        st.success("Sin medicamentos bajo el umbral con los filtros actuales. ✓")
    else:
        alertas_show = alertas[["departamento", "establecimiento", "nombre_med",
                     "categoria_med", "meses_cobertura", "indicador"]].copy()
        alertas_show["días_cobertura"] = (alertas_show["meses_cobertura"].astype(float) * 30).round(0)
        
        st.dataframe(
            alertas_show.sort_values("meses_cobertura"),
            width="stretch", hide_index=True, height=280)
        st.caption(f"Se muestran {len(alertas):,} de {int(resumen['alertas']):,} registros en alerta "
                   f"({int(resumen['eess'])} EESSs).")
