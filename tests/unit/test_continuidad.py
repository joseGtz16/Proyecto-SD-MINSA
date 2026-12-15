import io
from importlib import import_module
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest
import requests


@pytest.fixture
def modules(monkeypatch):
    src = Path(__file__).resolve().parents[2] / "src"
    for path in (src, src / "01_bronze/common", src / "02_silver"):
        monkeypatch.syspath_prepend(str(path))
    monkeypatch.setenv("S3_BUCKET", "test")
    dig = import_module("sources.digemid_source")
    monkeypatch.setattr(dig, "SAMPLE_MODE", False)
    monkeypatch.setattr(dig.time, "sleep", lambda seconds: None)
    return dig, import_module("sources.renipress_source")


def test_429_corta_lote_sin_reintentar(modules, monkeypatch):
    dig, _ = modules
    res = requests.Response()
    res.status_code = 429
    get = Mock(return_value=res)
    monkeypatch.setattr(dig.requests, "get", get)
    monkeypatch.setenv("DIGEMID_MONTHS_PER_RUN", "3")
    with pytest.raises(RuntimeError, match="429"):
        dig.run({})
    get.assert_called_once()


def test_conserva_solo_periodos_completos(modules, monkeypatch):
    dig, _ = modules
    monkeypatch.setenv("DIGEMID_MONTHS_PER_RUN", "2")
    fetch = Mock(side_effect=[([{"key": "PUNO_202401.xlsx"}], []), ([{}], [{"error": "incompleto"}])])  # gitleaks:allow
    monkeypatch.setattr(dig, "_ingest_month", fetch)
    result, patch = dig.run({})
    assert result["status"] == "partial"
    assert patch["ingested_months"] == ["202401"]
    assert patch["files_by_month"] == {"202401": ["PUNO_202401.xlsx"]}
    assert dig._generate_pending_months(set(patch["ingested_months"]))[0][:2] == (2024, 2)


def test_reanuda_sin_repetir_archivos(modules, monkeypatch):
    dig, _ = modules
    monkeypatch.setattr(dig, "_scrape_excel_links", lambda url: [{"region": "PUNO", "slug": "PUNO", "url": url}])
    monkeypatch.setattr(dig, "key_exists", lambda key: True)
    fetch = Mock()
    monkeypatch.setattr(dig, "_download_excel", fetch)
    result, _ = dig.run({})
    assert result["total_uploaded"] == 0
    fetch.assert_not_called()


def test_renipress_truncado_no_se_publica(modules, monkeypatch):
    _, reni = modules
    monkeypatch.setattr(reni, "_get_remote_total", lambda: 12)
    monkeypatch.setattr(reni, "_iter_all_pages", lambda: [{}])
    with pytest.raises(RuntimeError, match="incompleto"):
        reni.run({})


def test_corte_manual_sin_red(modules, monkeypatch):
    _, reni = modules
    fetch = Mock(side_effect=AssertionError("No consultar DKAN"))
    monkeypatch.setattr(reni, "_get_remote_total", fetch)
    state = {"renipress": {"source_mode": "manual", "snapshot": "2026-11-30",
                           "last_s3_key": "bronze/renipress/renipress_20261130.ndjson",
                           "total_records": 36388}}
    monkeypatch.setattr(reni, "key_exists", lambda key: True)
    result, patch = reni.run(state)
    assert result["records"] == 36388 and result["reason"] == "manual" and not patch
    monkeypatch.setattr(reni, "key_exists", lambda key: False)
    with pytest.raises(RuntimeError, match="ausente"):
        reni.run(state)


def test_csv_renipress(tmp_path, monkeypatch):
    import json

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    importer = import_module("import_renipress")
    path = tmp_path / "RENIPRESS_30-11-2026.csv"
    fields = sorted(importer.FIELDS)
    row = ";".join("00001234" if field == "COD_IPRESS" else "" for field in fields)
    path.write_text(";".join(fields) + "\n" + row + "\n", encoding="utf-8-sig")
    date, count, body = importer.convert(path)
    assert date.isoformat() == "2026-11-30" and count == 1
    assert json.loads(body)["COD_IPRESS"] == "00001234"
    with path.open("a", encoding="utf8") as f:
        f.write(row + "\n")
    with pytest.raises(ValueError, match="duplicado"):
        importer.convert(path)


def test_silver_excluye_mes_incompleto(modules):
    s3 = Mock()
    s3.get_object.return_value = {"Body": io.BytesIO(b'{"ingested_months":["202401"]}')}
    keys = ["PUNO_202401.xlsx", "PUNO_202402.xlsx"]
    assert import_module("silver_common").completed_digemid_keys(s3, "test", keys) == keys[:1]


def test_conciliacion_y_nulos(modules):
    aggregate = import_module("continuidad").aggregate
    df = pd.DataFrame(dict(periodo=["202401"] * 2, nomdisa=["PUNO"] * 2,
                           codigo_renipress=["1", "2"], desabastecido=[0.0, 2.0]))
    row, = aggregate("digemid", df)
    assert (row["registros"], row["casos"], row["establecimientos"]) == (2, 1, 2)
    df.loc[0, "desabastecido"] = None
    with pytest.raises(ValueError):
        aggregate("digemid", df)


def test_gate_rechaza_suites_no_evaluables(modules):
    silver = import_module("silver_common")
    with pytest.raises(ValueError, match="sin expectativas"):
        silver._enforce([], 1, "prueba")
    with pytest.raises(ValueError, match="inventada"):
        silver._fallback_validation("prueba", pd.DataFrame(), [
            {"expectation_type": "inventada"}], 0.5)


def test_archivo_excesivo_o_ruta_invalida(modules):
    from zipfile import ZipInfo
    from utils.archive import validate_archive
    archivo = Mock()
    entrada = ZipInfo("Hb/uno.csv")
    archivo.infolist.return_value = [entrada]
    validate_archive(archivo)
    entrada.file_size = 2**31
    with pytest.raises(ValueError):
        validate_archive(archivo)
    archivo.infolist.return_value = [ZipInfo("../fuera")]
    with pytest.raises(ValueError):
        validate_archive(archivo)


def test_manifest_digemid_excluye_sobrantes_y_detecta_faltantes(modules):
    import json
    silver = import_module("silver_common")
    s3 = Mock()
    state = dict(ingested_months=["202401"], files_by_month={"202401": ["PUNO_202401.xlsx"]})
    s3.get_object.side_effect = lambda **kw: {"Body": io.BytesIO(json.dumps(state).encode())}
    keys = ["PUNO_202401.xlsx", "OTRO_202401.xlsx"]
    assert silver.completed_digemid_keys(s3, "test", keys) == keys[:1]
    with pytest.raises(ValueError, match="incompleto"):
        silver.completed_digemid_keys(s3, "test", keys[1:])
