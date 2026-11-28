"""Página 1 — Dashboard principal: KPIs de anemia, mapa de calor, top EESSs."""
from __future__ import annotations

import plotly.express as px
import streamlit as st

from lib import redshift as rs


def render():
    st.title("🏥 Dashboard principal — Anemia infantil")

    kpis = rs.kpis_anemia_por_region()
    if kpis.empty:
        st.warning("Sin datos en hecho_atencion_anemia. Corre el DAG de Gold primero.")
        return

    total = int(kpis["casos"].sum())
    severa = int(kpis.loc[kpis["dx_anemia"].str.upper().str.contains("SEVERA"), "casos"].sum())
    moderada = int(kpis.loc[kpis["dx_anemia"].str.upper().str.contains("MODERADA"), "casos"].sum())
    con_anemia = int(kpis.loc[~kpis["dx_anemia"].str.upper().str.contains("NORMAL"), "casos"].sum())

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Atenciones totales", f"{total:,}")
    c2.metric("Con anemia", f"{con_anemia:,}",
              f"{100 * con_anemia / total:.1f}%" if total else "—")
    c3.metric("Anemia moderada", f"{moderada:,}")
    c4.metric("Anemia severa", f"{severa:,}",
              f"{100 * severa / total:.2f}%" if total else "—", delta_color="inverse")

    # ── KPIs por región: % por nivel de severidad ──
    st.subheader("Severidad por departamento (%)")
    pivot = kpis.pivot_table(index="departamento", columns="dx_anemia",
                             values="casos", aggfunc="sum", fill_value=0)
    pct = pivot.div(pivot.sum(axis=1), axis=0) * 100

    # ── Mapa de calor por departamento (plotly) ──
    fig = px.imshow(pct.round(1), text_auto=True, aspect="auto",
                    color_continuous_scale="Reds",
                    labels=dict(x="Severidad", y="Departamento", color="%"))
    fig.update_layout(height=max(420, 22 * len(pct)), margin=dict(l=0, r=0, t=10, b=0))
    st.plotly_chart(fig, width="stretch")

    # ── Top 10 EESSs con mayor prevalencia de anemia severa ──
    st.subheader("Top 10 EESSs — anemia severa")
    top = rs.top_eess_anemia_severa(10)
    if top.empty:
        st.info("Sin casos de anemia severa registrados.")
    else:
        colA, colB = st.columns([3, 2])
        with colA:
            st.dataframe(
                top[["establecimiento", "departamento", "diresa", "casos_severa"]],
                width="stretch", hide_index=True)
        with colB:
            figb = px.bar(top.sort_values("casos_severa"),
                          x="casos_severa", y="establecimiento", orientation="h",
                          color_discrete_sequence=["#d9534f"])
            figb.update_layout(height=380, margin=dict(l=0, r=0, t=10, b=0),
                               yaxis_title=None, xaxis_title="Casos severos")
            st.plotly_chart(figb, width="stretch")

    # ── Evolución temporal (si hay múltiples períodos) ──
    evo = rs.evolucion_temporal_anemia()
    if not evo.empty:
        evo["periodo"] = (evo["anio"].astype(int).astype(str) + "-"
                          + evo["mes"].astype(int).astype(str).str.zfill(2))
        if evo["periodo"].nunique() > 1:
            st.subheader("Evolución temporal")
            figl = px.line(evo, x="periodo", y="casos", color="dx_anemia", markers=True)
            figl.update_layout(height=360, margin=dict(l=0, r=0, t=10, b=0))
            st.plotly_chart(figl, width="stretch")
        else:
            st.caption("ℹ️ Un solo período cargado — la evolución temporal se "
                       "mostrará cuando existan más cargas batch.")
