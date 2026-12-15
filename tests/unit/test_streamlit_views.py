"""Pruebas offline. Instalar también src/streamlit/requirements.txt."""
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest


@pytest.fixture
def rs(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "src/streamlit"))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    from lib import redshift
    return redshift


def render(view):
    app = AppTest.from_string(f"from views import {view}\n{view}.render()", default_timeout=30).run()
    assert not app.exception and not app.error
    return app


def test_stock_filtros_y_limite(rs, monkeypatch):
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.executescript("""
        CREATE TABLE dim_establecimiento(id_establecimiento, nombre, codigo_renipress);
        INSERT INTO dim_establecimiento VALUES(1,'Centro','0001');
        CREATE TABLE dim_medicamento(id_medicamento,nombre_med,categoria_med);
        INSERT INTO dim_medicamento VALUES(1,'M1','A'), (2,'M2','B');
        CREATE TABLE dim_tiempo(id_tiempo,fecha,anio,mes);
        INSERT INTO dim_tiempo VALUES(1,'2026-01-01',2026,1),(2,'2025-12-01',2025,12);
        CREATE TABLE hecho_stock_medicamento(id_establecimiento,id_medicamento,id_tiempo,
            departamento,stock_total,consumo_total,meses_cobertura,indicador,flag_desabastecido);
        INSERT INTO hecho_stock_medicamento VALUES
            (1,1,1,'LIMA',3,1,3,'OK',0),(1,1,2,'LIMA SUR',0,1,0,'DESABASTECIDO',1),
            (1,2,1,'LIMA',1,0,NULL,NULL,0);
    """)

    def query(sql, params=()):
        return pd.read_sql_query(sql.replace("%s", "?"), db, params=params)

    monkeypatch.setattr(rs, "query_df", query)
    monkeypatch.setattr(rs, "LIMITE_STOCK", 1)
    try:
        assert rs.stock_base_simulador()["meses_cobertura"].tolist() == [3]
        assert rs.disponibilidad_por_categoria("LIMA", "M1", "202601")["registros"].tolist() == [1]
        app = render("stock")
        assert app.metric[0].value == "3"
        assert app.dataframe[0].value.iloc[0]["departamento"] == "LIMA SUR"
        app.selectbox[0].select("LIMA")
        app.selectbox[1].select("M2").run()
        assert not app.exception
        assert app.metric[1].value == "Sin datos"
    finally:
        db.close()


def test_predicciones_filtros_eess_mixtos_y_pdf(rs, monkeypatch):
    anemia = pd.DataFrame(dict(departamento=["LIMA", "PUNO"], establecimiento="Centro",
                               periodo="202601", probabilidad=[.8, .2],
                               prediccion=["Alto riesgo", "Bajo riesgo"]))
    stock = pd.DataFrame(dict(departamento="LIMA", establecimiento="Centro",
                              codigo_renipress="0001", nombre_med=["M1", "M2"],
                              categoria_med="A", periodo="202601", meses_cobertura_pred=2,
                              riesgo_pred=[.9, .1], indicador_pred=["critico", "ok"]))
    monkeypatch.setattr(rs, "obtener_periodos_disponibles", lambda: ["202601"])
    monkeypatch.setattr(rs, "pred_anemia_df", lambda periodo: anemia)
    monkeypatch.setattr(rs, "pred_cobertura_df", lambda periodo: stock)
    monkeypatch.setattr(rs, "pred_anomalias_df", lambda periodo: pd.DataFrame())
    monkeypatch.setattr(rs, "cobertura_pred_por_departamento", lambda periodo: pd.DataFrame())
    app = render("predicciones")
    assert [x.value for x in app.metric[3:6]] == ["1", "1", "0"]
    assert app.get("download_button")
    app.selectbox(key="anemia_depto").select("PUNO").run()
    assert [x.value for x in app.metric[:3]] == ["0", "0", "1"]
    assert not app.exception and not app.error


def test_simulador_invalida_escenario(rs, monkeypatch):
    df = pd.DataFrame([dict(departamento="PUNO", establecimiento="Centro", meses_cobertura=2)])
    monkeypatch.setattr(rs, "lista_departamentos_stock", lambda: ["PUNO"])
    monkeypatch.setattr(rs, "stock_base_simulador", lambda ambito: df)
    monkeypatch.setattr(rs, "casos_severa_por_departamento", pd.DataFrame)
    app = render("simulador")
    app.button[0].click().run()
    assert len(app.metric) == 4
    app.slider[0].set_value(100).run()
    assert not app.exception and len(app.metric) == 1


def test_dashboard_usa_bandera_del_diagnostico(rs, monkeypatch):
    df = pd.DataFrame(dict(departamento="PUNO", dx_anemia=["Sin clasificar", "Anemia Severa"],
                           es_anemia=[False, True], casos=[9, 1]))
    monkeypatch.setattr(rs, "kpis_anemia_por_region", lambda: df)
    monkeypatch.setattr(rs, "top_eess_anemia_severa", lambda limit: pd.DataFrame())
    monkeypatch.setattr(rs, "evolucion_temporal_anemia", pd.DataFrame)
    app = render("dashboard")
    assert [x.value for x in app.metric] == ["10", "1", "0", "1"]


def test_pipeline_error_http(rs, monkeypatch):
    import requests

    response = requests.Response()
    response.status_code = 503
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: response)
    app = render("pipeline")
    assert app.warning
