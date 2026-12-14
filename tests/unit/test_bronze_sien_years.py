"""El rango de años de SIEN-HIS sigue a la fecha de ejecución (no está fijo en el código)."""
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

COMMON = Path(__file__).resolve().parents[2] / "src" / "01_bronze" / "common"


@pytest.fixture()
def bronze(monkeypatch):
    monkeypatch.setenv("S3_BUCKET", "bucket-de-prueba")
    for var in ("SIEN_HIS_YEARS", "SIEN_HIS_START_YEAR"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.syspath_prepend(str(COMMON))
    for name in [n for n in sys.modules if n in ("config", "sources.sien_his_source")]:
        monkeypatch.delitem(sys.modules, name)
    import config
    from sources import sien_his_source
    return config, sien_his_source


def test_rango_va_de_2024_al_anio_de_ejecucion(bronze):
    config, _ = bronze
    assert config.sien_his_target_years(datetime(2026, 12, 14, tzinfo=timezone.utc)) == {2024, 2025, 2026}
    assert config.sien_his_target_years(datetime(2027, 1, 1, tzinfo=timezone.utc)) == {2024, 2025, 2026, 2027}


def test_anio_actual_antes_del_inicio_no_da_rango_vacio(bronze):
    config, _ = bronze
    assert config.sien_his_target_years(datetime(2023, 6, 1, tzinfo=timezone.utc)) == {2024}


def test_lista_explicita_anula_el_rango(bronze, monkeypatch):
    config, _ = bronze
    monkeypatch.setenv("SIEN_HIS_YEARS", "2025, 2026")
    assert config.sien_his_target_years() == {2025, 2026}


def test_filtro_acepta_anios_del_rango_y_rechaza_el_resto(bronze, monkeypatch):
    _, source = bronze
    monkeypatch.setattr(source, "SIEN_HIS_TARGET_YEARS", {2025, 2026})
    recursos = [
        {"name": "SIEN HIS Niños de 5 a 11 años 2026", "url": "http://x/a.zip"},
        {"name": "SIEN HIS Niños menores de 5 años 2025", "url": "http://x/b.zip"},
        {"name": "SIEN HIS Niños de 5 a 11 años 2023", "url": "http://x/c.zip"},
        {"name": "SIEN HIS Gestantes 2026", "url": "http://x/d.zip"},
    ]
    nombres = [r["name"] for r in source._filter_resources(recursos)]
    assert "SIEN HIS Niños de 5 a 11 años 2026" in nombres
    assert all("2023" not in n and "Gestantes" not in n for n in nombres)


@pytest.fixture()
def silver(monkeypatch):
    monkeypatch.setenv("S3_BUCKET", "bucket-de-prueba")
    for var in ("SIEN_ANIOS", "SIEN_START_YEAR"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.syspath_prepend(str(COMMON.parents[1] / "02_silver"))
    monkeypatch.delitem(sys.modules, "silver_common", raising=False)
    import silver_common
    return silver_common


def test_silver_sigue_el_mismo_rango_que_bronze(silver):
    assert silver.sien_anios(datetime(2026, 12, 14, tzinfo=timezone.utc)) == ["2024", "2025", "2026"]
    assert silver.sien_anios(datetime(2027, 3, 1, tzinfo=timezone.utc))[-1] == "2027"


def test_silver_respeta_lista_explicita(silver, monkeypatch):
    monkeypatch.setenv("SIEN_ANIOS", "2025, 2026")
    assert silver.sien_anios() == ["2025", "2026"]
    assert silver.resolve_args()["SIEN_ANIOS"] == "2025,2026"


def test_silver_sin_variable_usa_el_rango_dinamico(silver):
    assert silver.resolve_args()["SIEN_ANIOS"].split(",")[0] == "2024"
