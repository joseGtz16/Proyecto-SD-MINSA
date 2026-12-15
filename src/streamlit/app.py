"""
app.py — App Streamlit LOCAL del pipeline MINSA.

EJECUTAR (desde la raíz del repo, con el .env configurado):
    pip install -r src/streamlit/requirements.txt
    streamlit run src/streamlit/app.py

Se conecta a Redshift Serverless con las variables RDS_* del .env. TODOS los
queries están cacheados 1 hora (@st.cache_data ttl=3600 en lib/redshift.py):
Redshift permanece pausado la mayor parte del tiempo. El botón "Actualizar
datos" fuerza la recarga manual (st.cache_data.clear + st.rerun).
"""
from __future__ import annotations

import hmac
import os
import time

import streamlit as st

st.set_page_config(page_title="MINSA — Plataforma de Datos",
                   page_icon="🏥", layout="wide", initial_sidebar_state="expanded")

from styles import inject_minsa_styles
inject_minsa_styles()

# Acceso con contraseña: activo cuando existe STREAMLIT_PASSWORD (despliegue público).
CLAVE = os.getenv("STREAMLIT_PASSWORD", "")
if CLAVE and not st.session_state.get("autenticado"):
    with st.form("acceso"):
        intento = st.text_input("Contraseña", type="password")
        enviado = st.form_submit_button("Entrar")
    if enviado:
        if hmac.compare_digest(intento.encode(), CLAVE.encode()):
            st.session_state["autenticado"] = True
            st.rerun()
        time.sleep(2)  # frena los intentos repetidos
        st.error("Contraseña incorrecta.")
    st.stop()

from lib.redshift import ErrorConsulta  # noqa: E402
from views import dashboard, pipeline, predicciones, simulador, stock  # noqa: E402
# ── Sidebar: branding + recarga manual obligatoria ────────────────────────────
with st.sidebar:
    st.markdown(
        "<div style='text-align:center; padding: 10px 0;'>"
        "<h2 style='color:#0B4C84; margin:0; font-size:28px; font-weight:800;'>MINSA</h2>"
        "<div style='height:3px; background-color:#D32F2F; width:40px; margin: 8px auto;'></div>"
        "<div style='font-size:14px; font-weight:600; color:#333; letter-spacing:1px; margin-top:10px;'>PLATAFORMA DE DATOS</div>"
        "<div style='font-size:12px; color:#666; margin-top:5px;'>Anemia infantil · DCI · DIGEMID</div>"
        "</div>",
        unsafe_allow_html=True)
    st.write("")
    if st.button("🔄 Actualizar datos", width="stretch",
                 help="Limpia el caché (TTL 1h) y vuelve a consultar Redshift"):
        st.cache_data.clear()
        for key in ("sim", "sim_meta", "gemini_respuesta", "informe_predicciones"):
            st.session_state.pop(key, None)
        st.rerun()
    st.caption("Los datos se cachean 1 hora para mantener Redshift Serverless "
               "pausado (cargas batch poco frecuentes).")

# ── Navegación (st.navigation) ────────────────────────────────────────────────
pages = [
    st.Page(dashboard.render, title="Dashboard principal", icon="🏥",
            url_path="dashboard", default=True),
    st.Page(predicciones.render, title="Predicciones ML", icon="🤖",
            url_path="predicciones"),
    st.Page(simulador.render, title="Simulador de escenarios", icon="🎛️",
            url_path="simulador"),
    st.Page(stock.render, title="Stock de medicamentos", icon="💊",
            url_path="stock"),
    st.Page(pipeline.render, title="Pipeline distribuido", icon="🛰️",
            url_path="pipeline"),
]
if os.getenv("MINSA_OCULTAR_PIPELINE"):  # esa vista solo funciona con la nube privada
    pages = [p for p in pages if p.url_path != "pipeline"]
try:
    st.navigation(pages).run()
except ErrorConsulta as exc:
    st.error(str(exc))
