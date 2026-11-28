"""
redshift.py — Conexión a Redshift Serverless + queries CACHEADAS para Streamlit.

REGLA OBLIGATORIA DE CACHÉ: todos los queries pasan por query_df(), decorada
con @st.cache_data(ttl=3600). Nunca ejecutar SQL fuera de este módulo. Así
Redshift solo recibe llamadas 1 vez/hora por query distinta y permanece
pausado la mayor parte del tiempo (es Serverless, pago por uso).

El botón "Actualizar datos" del sidebar hace st.cache_data.clear() + st.rerun()
para forzar la recarga manual.

Credenciales: mismas variables del .env del proyecto (RDS_HOST, RDS_PORT=5439,
RDS_DB, RDS_USER, RDS_PASSWORD). El .env de la raíz se carga automáticamente
sin dependencia extra (parser propio, sin python-dotenv).
"""
from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path

import pandas as pd
import psycopg2
import streamlit as st

UMBRAL_MESES = float(os.getenv("DIGEMID_UMBRAL_MESES", "2"))
# 0.1 es el único valor con sentido: anomaly_score = -decision_function() de
# IsolationForest vive en ~[-0.5, 0.5] y en la práctica no pasa de ~0.13. Con el
# 3.0 que había aquí, es_anomalia nunca se cumplía y el resaltado quedaba muerto.
ANOMALY_THRESHOLD = float(os.getenv("ANOMALY_SCORE_THRESHOLD", "0.1"))


def _load_env() -> None:
    """Carga el .env de la raíz del repo en os.environ (sin sobrescribir)."""
    root = Path(__file__).resolve().parents[3]      # src/streamlit/lib -> raíz
    env_file = root / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.split("#")[0].strip()
        if key and value and key not in os.environ:
            os.environ[key] = value


_load_env()


def _db_config() -> dict:
    return dict(
        host=os.getenv("RDS_HOST", ""),
        port=int(os.getenv("RDS_PORT", "5439")),
        dbname=os.getenv("RDS_DB", "minsa_dw"),
        user=os.getenv("RDS_USER", "minsa_admin"),
        password=os.getenv("RDS_PASSWORD", ""),
        sslmode=os.getenv("RDS_SSLMODE", "require"),   # "disable" contra el PostgreSQL de la nube privada
        connect_timeout=30,   # margen para el resume de Redshift Serverless
    )


def _coerce_numeric(df: pd.DataFrame) -> pd.DataFrame:
    """Convierte a float las columnas NUMERIC de Redshift.

    psycopg2 mapea NUMERIC -> decimal.Decimal, así que la columna llega con dtype
    `object`. Eso rompe cosas en silencio: Series.round() se vuelve un no-op y
    Styler.format() revienta con TypeError si además hay un NULL. Se normaliza
    una sola vez aquí, en el único punto de acceso.
    """
    for col in df.columns:
        if df[col].dtype != object:
            continue
        muestra = df[col].dropna()
        if not muestra.empty and isinstance(muestra.iloc[0], Decimal):
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


@st.cache_data(ttl=3600, show_spinner="Consultando Redshift…")
def query_df(sql: str, params: tuple = ()) -> pd.DataFrame:
    """ÚNICO punto de acceso a Redshift. Cacheado 1 hora de forma obligatoria."""
    conn = psycopg2.connect(**_db_config())
    try:
        return _coerce_numeric(pd.read_sql(sql, conn, params=params or None))
    finally:
        conn.close()


# ── Queries de dominio (todas cacheadas vía query_df) ─────────────────────────

def kpis_anemia_por_region() -> pd.DataFrame:
    """% de atenciones por nivel de severidad y departamento."""
    return query_df("""
        SELECT g.departamento, d.dx_anemia, COUNT(*) AS casos
        FROM hecho_atencion_anemia h
        JOIN dim_geografia g   ON g.id_geografia = h.id_geografia
        JOIN dim_diagnostico d ON d.id_diagnostico = h.id_diagnostico
        GROUP BY g.departamento, d.dx_anemia
        ORDER BY g.departamento
    """)


def top_eess_anemia_severa(limit: int = 10) -> pd.DataFrame:
    return query_df("""
        SELECT e.nombre AS establecimiento, COALESCE(e.diresa,'SIN DATO') AS diresa,
               g.departamento, COUNT(*) AS casos_severa,
               e.latitud, e.longitud
        FROM hecho_atencion_anemia h
        JOIN dim_establecimiento e ON e.id_establecimiento = h.id_establecimiento
        JOIN dim_geografia g       ON g.id_geografia = h.id_geografia
        JOIN dim_diagnostico d     ON d.id_diagnostico = h.id_diagnostico
        WHERE UPPER(d.dx_anemia) LIKE '%%SEVERA%%'
        GROUP BY e.nombre, e.diresa, g.departamento, e.latitud, e.longitud
        ORDER BY casos_severa DESC
        LIMIT %s
    """, (limit,))


def evolucion_temporal_anemia() -> pd.DataFrame:
    return query_df("""
        SELECT t.anio, t.mes, d.dx_anemia, COUNT(*) AS casos
        FROM hecho_atencion_anemia h
        JOIN dim_tiempo t      ON t.id_tiempo = h.id_tiempo
        JOIN dim_diagnostico d ON d.id_diagnostico = h.id_diagnostico
        GROUP BY t.anio, t.mes, d.dx_anemia
        ORDER BY t.anio, t.mes
    """)


def pred_anemia_df(periodo: str | None = None) -> pd.DataFrame:
    """Predicciones de severidad de anemia desde pred_anemia."""
    sql = """
        SELECT version, codigo_renipress, departamento, establecimiento,
               periodo, prediccion, probabilidad, generado_en
        FROM pred_anemia
        WHERE 1=1
    """
    params = []
    if periodo and periodo != "(todos)":
        sql += " AND periodo = %s"
        params.append(periodo)
    sql += " ORDER BY generado_en DESC"
    return query_df(sql, tuple(params))


@st.cache_data(ttl=3600)
def _cols_pred_cobertura() -> set:
    """Columnas presentes en pred_cobertura. Permite que el dashboard funcione
    antes y después de la migración 05 (medicamento + riesgo_pred), en vez de
    reventar en la ventana intermedia."""
    df = query_df("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'pred_cobertura'
    """)
    return set(df["column_name"])


def pred_cobertura_df(periodo: str | None = None) -> pd.DataFrame:
    """Riesgo de desabastecimiento DIGEMID. Grano: establecimiento x medicamento."""
    cols = _cols_pred_cobertura()
    med = ("nombre_med, categoria_med"
           if "nombre_med" in cols else "NULL AS nombre_med, NULL AS categoria_med")
    riesgo = "riesgo_pred" if "riesgo_pred" in cols else "NULL AS riesgo_pred"
    orden = "riesgo_pred DESC NULLS LAST" if "riesgo_pred" in cols else "meses_cobertura_pred ASC"
    sql = f"""
        SELECT version, codigo_renipress, departamento, establecimiento,
               {med}, periodo, meses_cobertura_pred, dias_cobertura_pred,
               {riesgo}, indicador_pred, generado_en
        FROM pred_cobertura
        WHERE 1=1
    """
    params = []
    if periodo and periodo != "(todos)":
        sql += " AND periodo = %s"
        params.append(periodo)
    sql += f" ORDER BY {orden}"
    return query_df(sql, tuple(params))


def pred_anomalias_df(periodo: str | None = None) -> pd.DataFrame:
    """Anomalías de stock desde pred_anomalias."""
    sql = """
        SELECT version, codigo_renipress, departamento, establecimiento,
               codigo_med, periodo, anomaly_score, es_anomalia, generado_en
        FROM pred_anomalias
        WHERE es_anomalia = TRUE
    """
    params = []
    if periodo and periodo != "(todos)":
        sql += " AND periodo = %s"
        params.append(periodo)
    sql += " ORDER BY anomaly_score DESC"
    return query_df(sql, tuple(params))


def obtener_periodos_disponibles() -> list[str]:
    """Obtiene la lista de periodos únicos en las tablas de predicción."""
    df = query_df("""
        SELECT DISTINCT periodo FROM (
            SELECT periodo FROM pred_anemia
            UNION
            SELECT periodo FROM pred_cobertura
            UNION
            SELECT periodo FROM pred_anomalias
        ) ORDER BY periodo DESC
    """)
    return df["periodo"].tolist()


def cobertura_pred_por_departamento(periodo: str | None = None) -> pd.DataFrame:
    """Riesgo de desabastecimiento agregado por departamento.

    Cuando existe riesgo_pred (modelo nuevo), reporta el riesgo promedio y cuántos
    medicamentos quedan en alerta. Antes de la migración degrada a la cobertura
    promedio actual, para que el dashboard no reviente en la ventana intermedia.
    """
    cols = _cols_pred_cobertura()
    if "riesgo_pred" in cols:
        metricas = ("AVG(riesgo_pred) AS riesgo_prom, "
                    "SUM(CASE WHEN indicador_pred = 'critico' THEN 1 ELSE 0 END) AS n_en_riesgo, "
                    "COUNT(DISTINCT codigo_renipress) AS n_eess")
        orden = "riesgo_prom DESC"
    else:
        metricas = ("AVG(meses_cobertura_pred) AS meses_cobertura_prom, "
                    "MIN(meses_cobertura_pred) AS meses_cobertura_min, "
                    "COUNT(*) AS n_predicciones")
        orden = "meses_cobertura_prom"
    sql = f"SELECT departamento, {metricas} FROM pred_cobertura WHERE departamento IS NOT NULL"
    params = []
    if periodo and periodo != "(todos)":
        sql += " AND periodo = %s"
        params.append(periodo)
    sql += f" GROUP BY departamento ORDER BY {orden}"
    return query_df(sql, tuple(params))


def anomalias_stock() -> pd.DataFrame:
    """Anomalías detectadas en stock (compatibilidad con simulador)."""
    return query_df("""
        SELECT codigo_renipress, establecimiento, departamento,
               periodo, anomaly_score
        FROM pred_anomalias
        WHERE es_anomalia = TRUE
        ORDER BY anomaly_score DESC
        LIMIT 1000
    """)


def stock_medicamentos(departamento: str | None = None,
                       medicamento: str | None = None,
                       periodo: str | None = None) -> pd.DataFrame:
    sql = """
        SELECT h.departamento, e.nombre AS establecimiento,
               m.nombre_med, m.categoria_med,
               t.anio, t.mes, h.stock_total, h.consumo_total,
               h.meses_cobertura, h.indicador, h.flag_desabastecido
        FROM hecho_stock_medicamento h
        JOIN dim_establecimiento e ON e.id_establecimiento = h.id_establecimiento
        JOIN dim_medicamento m     ON m.id_medicamento = h.id_medicamento
        JOIN dim_tiempo t          ON t.id_tiempo = h.id_tiempo
        WHERE 1=1
    """
    params: list = []
    if departamento and departamento != "(todos)":
        sql += " AND UPPER(h.departamento) LIKE UPPER(%s)"
        params.append(f"%{departamento}%")
    if medicamento and medicamento != "(todos)":
        sql += " AND m.nombre_med = %s"
        params.append(medicamento)
    if periodo and periodo != "(todos)":
        anio, mes = int(periodo[:4]), int(periodo[4:6])
        sql += " AND t.anio = %s AND t.mes = %s"
        params.extend([anio, mes])
    sql += " LIMIT 20000"
    return query_df(sql, tuple(params))


def disponibilidad_por_categoria() -> pd.DataFrame:
    return query_df("""
        SELECT m.categoria_med, AVG(h.meses_cobertura) AS meses_cobertura_prom,
               ROUND(100.0 * SUM(h.flag_desabastecido) / COUNT(*), 1) AS pct_desabastecido,
               COUNT(*) AS registros
        FROM hecho_stock_medicamento h
        JOIN dim_medicamento m ON m.id_medicamento = h.id_medicamento
        GROUP BY m.categoria_med ORDER BY 2
    """)


def stock_base_simulador(departamento: str | None = None) -> pd.DataFrame:
    """Base del simulador: cobertura promedio por EESS del último período."""
    sql = """
        SELECT h.departamento, e.nombre AS establecimiento, e.codigo_renipress,
               AVG(h.meses_cobertura) AS meses_cobertura
        FROM hecho_stock_medicamento h
        JOIN dim_establecimiento e ON e.id_establecimiento = h.id_establecimiento
        WHERE h.id_tiempo = (SELECT MAX(id_tiempo) FROM hecho_stock_medicamento)
    """
    params: list = []
    if departamento and departamento != "(todos)":
        sql += " AND UPPER(h.departamento) LIKE UPPER(%s)"
        params.append(f"%{departamento}%")
    sql += " GROUP BY 1, 2, 3"
    return query_df(sql, tuple(params))


def casos_severa_por_departamento() -> pd.DataFrame:
    return query_df("""
        SELECT g.departamento, COUNT(*) AS casos_severa
        FROM hecho_atencion_anemia h
        JOIN dim_geografia g   ON g.id_geografia = h.id_geografia
        JOIN dim_diagnostico d ON d.id_diagnostico = h.id_diagnostico
        WHERE UPPER(d.dx_anemia) LIKE '%%SEVERA%%'
        GROUP BY 1
    """)


def lista_departamentos_stock() -> list[str]:
    df = query_df("SELECT DISTINCT departamento FROM hecho_stock_medicamento "
                  "WHERE departamento IS NOT NULL ORDER BY 1")
    return df["departamento"].tolist()


def lista_medicamentos() -> list[str]:
    df = query_df("SELECT DISTINCT nombre_med FROM dim_medicamento ORDER BY 1")
    return df["nombre_med"].tolist()


def lista_periodos() -> list[str]:
    df = query_df("""
        SELECT DISTINCT t.anio, t.mes FROM hecho_stock_medicamento h
        JOIN dim_tiempo t ON t.id_tiempo = h.id_tiempo ORDER BY 1 DESC, 2 DESC
    """)
    return [f"{int(r.anio)}{int(r.mes):02d}" for r in df.itertuples()]
