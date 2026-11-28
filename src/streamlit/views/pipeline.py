"""Página 5 — Pipeline distribuido (nube privada): corridas, pasos y línea de tiempo en vivo.

Streamlit es request/response (se re-ejecuta al interactuar), así que la vista en
tiempo real se incrusta desde el realtime-gateway (WebSocket). El estado consolidado
de las corridas se lee de la API REST (que lo toma del catálogo).

    MINSA_API_URL=http://localhost         (gateway nginx de la nube privada)
"""
from __future__ import annotations

import os

import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components

API = os.getenv("MINSA_API_URL", "http://localhost").rstrip("/")
WS_DEMO = os.getenv("MINSA_WS_DEMO_URL", f"{API}/ws-demo/")


def render():
    st.title("🛰️ Pipeline distribuido (nube privada)")
    st.caption("Saga coreografiada por eventos en RabbitMQ · 2PC en Gold · scatter-gather en Silver")

    try:
        runs = requests.get(f"{API}/api/v1/pipeline/runs", timeout=5).json()
    except requests.RequestException as exc:
        st.warning(f"No se pudo contactar al api-service en {API}: {exc}. "
                   "¿Está levantado compose.private-cloud.yaml?")
        return

    c1, c2 = st.columns([1, 3])
    with c1:
        with_ml = st.checkbox("Incluir ML")
        if st.button("▶️ Nueva corrida", type="primary"):
            r = requests.post(f"{API}/api/v1/pipeline/runs", json={"with_ml": with_ml}, timeout=15)
            if r.ok:
                st.success(f"Corrida {r.json()['run_id'][:8]} creada")
                st.rerun()
            elif r.status_code in (401, 403):   # AUTH_ENABLED=true: escrituras con token y rol 'operador'
                st.error(f"{r.status_code}: {r.json().get('detail')}. Con la seguridad OIDC activa, "
                         "inicia sesión en la línea de tiempo de abajo y lanza la corrida desde ahí.")
            else:
                st.error(f"No se pudo crear la corrida ({r.status_code}): {r.text[:200]}")
    with c2:
        if runs:
            df = pd.DataFrame(runs)[["run_id", "status", "sources", "with_ml", "requested_at", "finished_at"]]
            st.dataframe(df, hide_index=True, width="stretch")

    if runs:
        sel = st.selectbox("Detalle de corrida", [r["run_id"] for r in runs])
        run = requests.get(f"{API}/api/v1/pipeline/runs/{sel}", timeout=5).json()
        steps = pd.DataFrame(run["steps"])
        if not steps.empty:
            st.dataframe(steps[["step", "status", "worker", "attempts", "started_at", "finished_at"]],
                         hide_index=True, width="stretch")

    st.subheader("Línea de tiempo en vivo (WebSocket)")
    if hasattr(st, "iframe"):            # Streamlit >= 1.50 (components.v1.iframe está deprecado)
        st.iframe(WS_DEMO, height=900)
    else:
        components.iframe(WS_DEMO, height=900, scrolling=True)
