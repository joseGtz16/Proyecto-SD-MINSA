"""DAG de Airflow: comprobaciones estaticas, sin Airflow.

La carga real con DagBag (la que detecta ImportError) corre dentro de la imagen de Airflow en
`scripts/validate.py pr` (paso `dags`). Esto cubre lo que se puede comprobar sin ella.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DAGS = ROOT / "dags"
ARCHIVOS = sorted(DAGS.glob("*.py"))
# Donde Airflow encuentra los modulos locales: carpeta de DAG (dags/) y PYTHONPATH=/opt/airflow/src (src/)
RAICES = (DAGS, ROOT / "src")


def _modulos_importados(tree: ast.AST) -> set[str]:
    mods: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
            mods.add(n.module.split(".")[0])
    return mods


def _existe_local(nombre: str) -> bool:
    return any((r / f"{nombre}.py").exists() or (r / nombre / "__init__.py").exists() for r in RAICES)


@pytest.mark.parametrize("path", ARCHIVOS, ids=lambda p: p.name)
def test_compila(path):
    ast.parse(path.read_bytes(), filename=str(path))


@pytest.mark.parametrize("path", [p for p in ARCHIVOS if p.name != "ml_config.py"], ids=lambda p: p.name)
def test_los_imports_locales_resuelven(path):
    """Un import a un modulo que no existe solo se descubre hoy en el EC2 de produccion."""
    candidatos = _modulos_importados(ast.parse(path.read_bytes()))
    locales = {m for m in candidatos if (DAGS / f"{m}.py").exists() or (DAGS / m).is_dir()
               or (ROOT / "src" / m).is_dir() or (ROOT / "src" / f"{m}.py").exists()}
    faltan = {m for m in locales if not _existe_local(m)}
    assert not faltan, f"{path.name} importa modulos locales inexistentes: {sorted(faltan)}"


def test_los_dag_id_son_unicos_y_ninguno_corre_solo():
    """schedule=None en todos: nada consume Batch/Redshift sin que alguien lo lance."""
    ids, con_horario = [], []
    for p in ARCHIVOS:
        for n in ast.walk(ast.parse(p.read_bytes())):
            if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) == "DAG":
                kw = {k.arg: k.value for k in n.keywords}
                if "dag_id" in kw and isinstance(kw["dag_id"], ast.Constant):
                    ids.append(kw["dag_id"].value)
                sched = kw.get("schedule") or kw.get("schedule_interval")
                if sched is not None and not (isinstance(sched, ast.Constant) and sched.value is None):
                    con_horario.append(p.name)
    assert ids, "no se encontro ningun DAG(dag_id=...)"
    assert len(ids) == len(set(ids)), f"dag_id duplicados: {ids}"
    assert not con_horario, f"DAG con horario automatico (consumen costo sin que nadie los lance): {con_horario}"
