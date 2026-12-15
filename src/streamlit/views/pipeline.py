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
        response = requests.get(f"{API}/api/v1/pipeline/runs", timeout=5)
        response.raise_for_status()
        runs = response.json()
        if not isinstance(runs, list) or not all(isinstance(r, dict) and r.get("run_id") for r in runs):
            st.warning("La API devolvió una lista de corridas no válida.")
            return
    except requests.RequestException as exc:
        st.warning(f"No se pudo contactar al api-service en {API}: {exc}. "
                   "¿Está levantado compose.private-cloud.yaml?")
        return

    c1, c2 = st.columns([1, 3])
    with c1:
        with_ml = st.checkbox("Incluir ML")
        if st.button("▶️ Nueva corrida", type="primary"):
            try:
                r = requests.post(f"{API}/api/v1/pipeline/runs", json={"with_ml": with_ml}, timeout=15)
                if r.status_code in (401, 403):
                    st.error("Se requiere el rol operador. Inicia sesión en la línea de tiempo.")
                else:
                    r.raise_for_status()
                    st.rerun()
            except requests.RequestException:
                st.error("No se pudo confirmar la creación. Actualiza la lista antes de reintentar.")
    with c2:
        if runs:
            df = pd.DataFrame(runs).reindex(columns=["run_id", "status", "sources", "with_ml", "requested_at", "finished_at"])
            st.dataframe(df, hide_index=True, width="stretch")

    if runs:
        sel = st.selectbox("Detalle de corrida", [r["run_id"] for r in runs])
        try:
            response = requests.get(f"{API}/api/v1/pipeline/runs/{sel}", timeout=5)
            response.raise_for_status()
            run = response.json()
            if not isinstance(run, dict) or not isinstance(run.get("steps"), list):
                st.warning("Detalle de corrida no disponible.")
            elif run["steps"]:
                columns = ["step", "status", "worker", "attempts", "started_at", "finished_at"]
                st.dataframe(pd.DataFrame(run["steps"]).reindex(columns=columns),
                             hide_index=True, width="stretch")
        except requests.RequestException:
            st.warning("No se pudo consultar el detalle de la corrida.")

    st.subheader("Línea de tiempo en vivo (WebSocket)")
    if hasattr(st, "iframe"):            # Streamlit >= 1.50 (components.v1.iframe está deprecado)
        st.iframe(WS_DEMO, height=900)
    else:
        components.iframe(WS_DEMO, height=900, scrolling=True)
