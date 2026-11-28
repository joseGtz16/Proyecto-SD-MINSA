"""
simulador.py — Heurística LOCAL del simulador de escenarios.

DOCUMENTACIÓN DE LA HEURÍSTICA (no llama a SageMaker; costo y latencia cero,
no modifica datos reales):

  1. Cobertura simulada por EESS (proporcionalidad directa stock→cobertura,
     consistente con la definición meses_cobertura = stock / consumo mensual):
         meses_cobertura_sim = meses_cobertura * (1 - reduccion_stock/100)

  2. Zona crítica: un EESS entra en crisis si
         meses_cobertura_sim < DIGEMID_UMBRAL_MESES   (default 2)

  3. Casos de anemia severa simulados (escala lineal del histórico):
         casos_severa_sim = casos_severa_actual * (1 + incremento_anemia/100)

  Es una aproximación de primer orden sobre los datos reales de Gold; las
  predicciones "oficiales" siguen siendo las de SageMaker en pred_cobertura.
"""
from __future__ import annotations

import pandas as pd

from lib.redshift import UMBRAL_MESES


def simular_escenario(stock_df: pd.DataFrame,
                      casos_severa_actual: float,
                      reduccion_stock: float,
                      incremento_anemia: float) -> dict:
    """
    Aplica la heurística sobre el DataFrame base (departamento, establecimiento,
    codigo_renipress, meses_cobertura). Devuelve dict con el detalle simulado,
    los EESSs críticos y las magnitudes del escenario.
    """
    df = stock_df.dropna(subset=["meses_cobertura"]).copy()
    factor = 1 - max(0.0, min(100.0, reduccion_stock)) / 100.0

    df["meses_cobertura"] = df["meses_cobertura"].astype(float)
    df["meses_cobertura_sim"] = df["meses_cobertura"] * factor
    df["critico_actual"] = df["meses_cobertura"] < UMBRAL_MESES
    df["critico_sim"] = df["meses_cobertura_sim"] < UMBRAL_MESES

    criticos = (df[df["critico_sim"]]
                .sort_values("meses_cobertura_sim")
                .to_dict("records"))
    nuevos = df[df["critico_sim"] & ~df["critico_actual"]]

    casos_sim = float(casos_severa_actual) * (1 + max(0.0, incremento_anemia) / 100.0)

    return {
        "detalle": df,
        "criticos": criticos,
        "eess_evaluados": len(df),
        "eess_criticos": len(criticos),
        "eess_nuevos_criticos": len(nuevos),
        "casos_severa_actual": float(casos_severa_actual),
        "casos_severa_sim": casos_sim,
        "umbral_meses": UMBRAL_MESES,
    }
