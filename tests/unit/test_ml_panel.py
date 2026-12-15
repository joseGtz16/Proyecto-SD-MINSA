"""Contratos de los modelos sin acceso a S3."""
from pathlib import Path

import pandas as pd
import pytest


@pytest.fixture
def digemid(monkeypatch):
    monkeypatch.setenv("S3_BUCKET", "prueba")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "src/ml"))
    import train_digemid_model
    return train_digemid_model


def test_panel_unico_por_mes_y_sin_saltos(digemid):
    df = pd.DataFrame(dict(
        codigo_renipress="01", codigo_med="02", departamento="LIMA",
        categoria_med=["A", "B", "B", "B"], periodo=["202512", "202512", "202601", "202603"],
        stock_total=[2, 6, 0, 4], consumo_total=1, cpa=1, precio_unitario=1,
        es_petitorio=True, es_estrategico=False, establecimiento="E", nombre_med="M",
    ))
    panel = digemid.construir_panel(df)
    assert panel["periodo"].tolist() == ["202512"]
    assert panel["meses_cobertura"].tolist() == [4]
    assert panel[digemid.TARGET].tolist() == [1]
    assert digemid.idx_a_periodo(panel["periodo_idx"].iloc[0] + 1) == "202601"
    infer = digemid.construir_panel(df, con_target=False)
    assert len(infer) == 3
    assert pd.isna(infer.iloc[-1]["meses_cobertura_lag1"])


def test_corte_temporal_sin_reutilizar_test(digemid):
    panel = pd.DataFrame({"periodo": ["202512", "202601", "202602"]})
    fit, val, test = digemid.dividir_panel(panel, "202601")
    assert [x.periodo.tolist() for x in (fit, val, test)] == [["202512"], ["202601"], ["202602"]]
    with pytest.raises(ValueError):
        digemid.dividir_panel(panel.iloc[:2], "202601")


def test_riesgo_sin_variables_concurrentes(digemid):
    import train_anemia_model as severidad
    import train_anemia_risk_model as riesgo
    assert not set(riesgo.FEATURES).intersection(severidad.FUGA)
    assert not set(riesgo.FEATURES).intersection(severidad.FEATURES_CONCURRENTES)


@pytest.mark.parametrize("objetivo", [0, 1.1])
def test_recall_invalido(digemid, objetivo):
    import train_anemia_risk_model as riesgo
    for module in (digemid, riesgo):
        with pytest.raises(ValueError, match="recall"):
            module._umbral_para_recall([0, 1], [0.1, 0.9], objetivo)
