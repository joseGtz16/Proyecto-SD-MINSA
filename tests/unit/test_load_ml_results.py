"""load_ml_results (Gold, predicciones ML): integridad ante fallos de lectura y de carga.

Defecto corregido: `_read_csv` devolvia un DataFrame vacio ante CUALQUIER error, la tabla se
omitia y la purga posterior borraba las versiones anteriores, dejando la tabla que lee la app
movil en 0 filas sin que nada fallara.
"""
from __future__ import annotations

import importlib.util
import io
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("psycopg2")
pytest.importorskip("boto3")
from botocore.exceptions import ClientError  # noqa: E402

GOLD = Path(__file__).resolve().parents[2] / "src" / "03_gold"


@pytest.fixture(scope="module")
def mod():
    mp = pytest.MonkeyPatch()
    mp.setenv("S3_BUCKET", "bucket-de-prueba")
    mp.setenv("AWS_DEFAULT_REGION", "us-east-1")
    mp.setenv("DEPLOY_TARGET", "private")          # gold_common no consulta Secrets Manager
    mp.syspath_prepend(str(GOLD))
    spec = importlib.util.spec_from_file_location("load_ml_results_bajo_prueba", GOLD / "load_ml_results.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    yield m
    mp.undo()


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "x"}}, "GetObject")


class FakeS3:
    def __init__(self, objects=None, error=None):
        self.objects, self.error = objects or {}, error

    def get_object(self, Bucket, Key):  # noqa: N803 -- firma de boto3
        if self.error:
            raise self.error
        if Key not in self.objects:
            raise _client_error("NoSuchKey")
        return {"Body": io.BytesIO(self.objects[Key])}


class FakeCursor:
    def __init__(self, columnas_existentes=()):
        self.sql, self.rowcount = [], 3
        self._cols = [(c,) for c in columnas_existentes]

    def execute(self, sql, params=None):
        self.sql.append((" ".join(sql.split()), params))

    def fetchall(self):
        return self._cols

    def fetchone(self):
        return (0,)           # resumen final de main(): SELECT count(*)

    def close(self):
        pass


class FakeConn:
    def __init__(self):
        self.commits = self.rollbacks = 0

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


# ── _read_csv ────────────────────────────────────────────────────────────────

def test_read_csv_objeto_ausente_es_sin_datos(mod, monkeypatch):
    monkeypatch.setattr(mod, "S3", FakeS3())
    assert mod._read_csv("gold/ml/predictions/anemia/", "output/predictions.csv").empty


def test_read_csv_lee_el_csv(mod, monkeypatch):
    key = "gold/ml/predictions/anemia/output/predictions.csv"
    monkeypatch.setattr(mod, "S3", FakeS3({key: b"a,b\n1,2\n3,4\n"}))
    df = mod._read_csv("gold/ml/predictions/anemia/", "output/predictions.csv")
    assert list(df.columns) == ["a", "b"] and len(df) == 2


@pytest.mark.parametrize("code", ["AccessDenied", "InternalError", "SlowDown"])
def test_read_csv_error_real_se_propaga(mod, monkeypatch, code):
    """Antes se tragaba y la purga dejaba la tabla vacia."""
    monkeypatch.setattr(mod, "S3", FakeS3(error=_client_error(code)))
    with pytest.raises(ClientError):
        mod._read_csv("p/", "x.csv")


def test_read_csv_corrupto_se_propaga(mod, monkeypatch):
    monkeypatch.setattr(mod, "S3", FakeS3({"p/x.csv": b""}))        # 0 bytes: no es un CSV valido
    with pytest.raises(pd.errors.EmptyDataError):
        mod._read_csv("p/", "x.csv")


# ── purga de versiones antiguas ──────────────────────────────────────────────

def test_purga_solo_toca_tablas_con_datos_nuevos(mod):
    cur = FakeCursor()
    mod._purgar_versiones_antiguas(cur, "v2", {"pred_anemia": 10, "pred_cobertura": 0, "pred_anomalias": 5})
    borradas = [sql for sql, _ in cur.sql]
    assert any("pred_anemia" in s for s in borradas)
    assert any("pred_anomalias" in s for s in borradas)
    assert not any("pred_cobertura" in s for s in borradas), "una tabla sin datos nuevos NO debe purgarse"


def test_purga_sin_ningun_dato_no_borra_nada(mod):
    cur = FakeCursor()
    mod._purgar_versiones_antiguas(cur, "v2", {"pred_anemia": 0, "pred_cobertura": 0, "pred_anomalias": 0})
    assert cur.sql == []


# ── _cargar_todo ─────────────────────────────────────────────────────────────

def test_cargar_todo_sin_ninguna_prediccion_es_error(mod, monkeypatch):
    for f in ("_load_anemia", "_load_cobertura", "_load_anomalias"):
        monkeypatch.setattr(mod, f, lambda cur, version: 0)
    with pytest.raises(RuntimeError, match="ninguna prediccion"):
        mod._cargar_todo(FakeCursor(), "v1")


def test_cargar_todo_devuelve_filas_por_tabla(mod, monkeypatch):
    monkeypatch.setattr(mod, "_load_anemia", lambda cur, version: 7)
    monkeypatch.setattr(mod, "_load_cobertura", lambda cur, version: 0)      # anomalias/cobertura opcionales
    monkeypatch.setattr(mod, "_load_anomalias", lambda cur, version: 2)
    assert mod._cargar_todo(FakeCursor(), "v1") == {"pred_anemia": 7, "pred_cobertura": 0, "pred_anomalias": 2}


# ── main(): carga + purga en UNA transaccion ─────────────────────────────────

def _preparar_main(mod, monkeypatch, conn):
    monkeypatch.setattr(mod.psycopg2, "connect", lambda **kw: _ConnConCursor(conn))
    monkeypatch.setattr(mod, "_asegurar_columnas_medicamento", lambda cur, c=None: None)


class _ConnConCursor(FakeConn):
    """Envuelve FakeConn para que main() pueda pedir cursor() y close()."""

    def __init__(self, base):
        self.base = base

    def cursor(self):
        return FakeCursor()

    def commit(self):
        self.base.commit()

    def rollback(self):
        self.base.rollback()

    def close(self):
        pass

    autocommit = False


def test_main_confirma_una_sola_vez_al_cargar_y_purgar(mod, monkeypatch):
    conn = FakeConn()
    _preparar_main(mod, monkeypatch, conn)
    monkeypatch.setattr(mod, "_cargar_todo", lambda cur, version: {"pred_anemia": 3, "pred_cobertura": 1, "pred_anomalias": 0})
    mod.main()
    assert conn.commits == 1 and conn.rollbacks == 0


def test_main_revierte_y_propaga_si_la_carga_falla(mod, monkeypatch):
    conn = FakeConn()
    _preparar_main(mod, monkeypatch, conn)

    def falla(cur, version):
        raise RuntimeError("boom")
    monkeypatch.setattr(mod, "_cargar_todo", falla)
    with pytest.raises(RuntimeError, match="boom"):
        mod.main()
    assert conn.rollbacks == 1 and conn.commits == 0, "ningun commit: las tablas no deben quedar a medias"


# ── migracion de esquema ─────────────────────────────────────────────────────

def test_migracion_anade_solo_las_columnas_que_faltan(mod):
    cur, conn = FakeCursor(columnas_existentes=["riesgo_tamizaje_prob"]), FakeConn()
    mod._asegurar_columnas(cur, "pred_anemia",
                           {"riesgo_tamizaje_prob": "NUMERIC(6,4)", "riesgo_tamizaje_pred": "BOOLEAN"}, conn, "t")
    alters = [s for s, _ in cur.sql if s.startswith("ALTER TABLE")]
    assert alters == ["ALTER TABLE pred_anemia ADD COLUMN riesgo_tamizaje_pred BOOLEAN;"]
    assert conn.commits == 1


def test_migracion_idempotente_no_hace_nada_si_ya_estan(mod):
    cur = FakeCursor(columnas_existentes=["riesgo_tamizaje_prob", "riesgo_tamizaje_pred"])
    mod._asegurar_columnas(cur, "pred_anemia",
                           {"riesgo_tamizaje_prob": "NUMERIC(6,4)", "riesgo_tamizaje_pred": "BOOLEAN"}, None, "t")
    assert not [s for s, _ in cur.sql if s.startswith("ALTER")]


def test_codigos_con_ceros_iniciales(mod, monkeypatch):
    csv = b"codigo_renipress,codigo_med,periodo,probabilidad\n00017,008,202601,0.48410087719298245\n"
    monkeypatch.setattr(mod, "S3", FakeS3({"pred.csv": csv}))
    row = mod._read_csv("", "pred.csv").iloc[0]
    assert tuple(row) == ("00017", "008", "202601", 0.48410087719298245)
