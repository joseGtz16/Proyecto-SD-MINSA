import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def worker():
    spec = importlib.util.spec_from_file_location(
        "silver_worker_main", ROOT / "services" / "silver-worker" / "main.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)          # Service(...) no conecta a nada hasta start()
    return mod


class FakeDetalle:
    @staticmethod
    def parse_key(key):
        base = key.rsplit("/", 1)[-1][:-5]
        region, periodo = base.rsplit("_", 1)
        return region, periodo


FILES = [f"bronze/digemid/{p[:4]}/{p[4:]}/{r}_{p}.xlsx"
         for p in ("202601", "202602", "202603", "202604", "202605", "202606")
         for r in ("AMAZONAS", "ANCASH")]


def test_modo_muestra_acota_a_los_periodos_mas_recientes(worker, monkeypatch):
    monkeypatch.setenv("SAMPLE_MODE", "true")
    monkeypatch.setenv("DIGEMID_DETALLE_MAX_PERIODOS", "4")
    sel = worker._acotar_periodos(FakeDetalle, FILES)
    assert len(sel) == 8                                         # 4 periodos x 2 regiones
    assert {FakeDetalle.parse_key(k)[1] for k in sel} == {"202603", "202604", "202605", "202606"}


def test_sin_modo_muestra_no_acota(worker, monkeypatch):
    monkeypatch.setenv("SAMPLE_MODE", "false")
    assert worker._acotar_periodos(FakeDetalle, FILES) == FILES


def test_tope_cero_desactiva(worker, monkeypatch):
    monkeypatch.setenv("SAMPLE_MODE", "true")
    monkeypatch.setenv("DIGEMID_DETALLE_MAX_PERIODOS", "0")
    assert worker._acotar_periodos(FakeDetalle, FILES) == FILES
