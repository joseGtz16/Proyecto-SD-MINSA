"""Las suites de calidad de Silver (src/02_silver/expectations/*.json) solo usan expectativas que existen.

Por que importa: `silver_common.run_quality_gate` OMITE con un log las expectativas desconocidas
(`! expectativa desconocida, omitida`) y, si no queda ninguna evaluable, deja pasar el gate. Una suite con un
nombre mal escrito o de una version de Great Expectations que ya no lo tiene valida MENOS de lo que parece, en
silencio. Esta prueba lo convierte en un fallo de CI, y es la red que permite volver el gate "fail-closed".
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

ge = pytest.importorskip("great_expectations")
from great_expectations.dataset import PandasDataset  # noqa: E402

SUITES = sorted((Path(__file__).resolve().parents[2] / "src" / "02_silver" / "expectations").glob("*.json"))


def test_hay_suites():
    assert SUITES


@pytest.mark.parametrize("path", SUITES, ids=lambda p: p.stem)
def test_todas_las_expectativas_existen_en_great_expectations(path):
    suite = json.loads(path.read_text(encoding="utf-8"))
    desconocidas = [e["expectation_type"] for e in suite["expectations"]
                    if not hasattr(PandasDataset, e["expectation_type"])]
    assert not desconocidas, f"{path.name}: expectativas que GE {ge.__version__} no tiene -> {desconocidas}"


@pytest.mark.parametrize("path", SUITES, ids=lambda p: p.stem)
def test_la_suite_declara_nombre_dataset_y_expectativas(path):
    suite = json.loads(path.read_text(encoding="utf-8"))
    assert suite.get("suite_name") == path.stem, "el nombre de la suite debe coincidir con el archivo"
    assert suite.get("dataset"), "falta el dataset sobre el que se evalua"
    assert suite["expectations"], "una suite sin expectativas no valida nada"
    for e in suite["expectations"]:
        assert isinstance(e.get("kwargs"), dict), f"{e.get('expectation_type')}: faltan kwargs"
