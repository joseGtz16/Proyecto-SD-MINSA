import streamlit as st

def inject_minsa_styles():
    st.markdown("""
    <style>
        /* Variables Institucionales MINSA */
        :root {
            --minsa-blue: #0B4C84;
            --minsa-red: #D32F2F;
            --minsa-gray: #F4F6F9;
            --minsa-text: #333333;
            --minsa-white: #FFFFFF;
        }

        /* Tipografía general */
        body {
            color: var(--minsa-text);
        }
        
        /* Ocultar barra superior de Streamlit (Modo oscuro, deploy, etc) */
        [data-testid="stToolbar"] {
            display: none !important;
        }

        /* Bloquear el colapso del Sidebar (Siempre abierto) */
        [data-testid="collapsedControl"], 
        [data-testid="stSidebarCollapseButton"] {
            display: none !important;
        }

        /* Títulos */
        h1, h2, h3 {
            color: var(--minsa-blue) !important;
            font-weight: 700 !important;
        }

        /* Botones primarios */
        .stButton button[data-baseweb="button"] {
            background-color: var(--minsa-blue) !important;
            color: white !important;
            border-radius: 6px !important;
            border: none !important;
            font-weight: 600 !important;
            transition: background-color 0.3s ease;
        }
        
        .stButton button[data-baseweb="button"]:hover {
            background-color: #083760 !important;
        }

        /* Paneles y cards */
        div[data-testid="stMetricValue"] {
            color: var(--minsa-blue) !important;
            font-weight: bold !important;
        }

        /* Ajustes de tablas */
        .stDataFrame {
            border-radius: 8px !important;
            overflow: hidden !important;
            box-shadow: 0 4px 6px rgba(0,0,0,0.05);
        }

        /* Contenedores con borde */
        div[data-testid="stVerticalBlockBorderWrapper"] > div {
            border-radius: 12px !important;
            border-color: #e2e8f0 !important;
            background-color: var(--minsa-white);
            box-shadow: 0 2px 4px rgba(0,0,0,0.02);
        }
    </style>
    """, unsafe_allow_html=True)
