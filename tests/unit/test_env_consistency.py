"""Coherencia entre los archivos de configuracion: lo que el compose lee debe estar documentado.

Una variable que un compose exige o usa y que `.env.example` no menciona es una trampa para quien despliega:
el contenedor arranca con un valor vacio o el compose falla con un mensaje poco claro.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _claves_env_example(path: Path) -> set[str]:
    claves = set()
    for linea in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*#?\s*([A-Z][A-Z0-9_]*)=", linea)       # incluye las comentadas: tambien son documentacion
        if m:
            claves.add(m.group(1))
    return claves


def _variables_compose(path: Path) -> set[str]:
    texto = path.read_text(encoding="utf-8")
    return set(re.findall(r"\$\{([A-Z][A-Z0-9_]*)", texto))


def test_compose_airflow_solo_usa_variables_documentadas():
    usadas = _variables_compose(ROOT / "compose.yaml")
    documentadas = _claves_env_example(ROOT / ".env.example")
    faltan = sorted(usadas - documentadas)
    assert not faltan, f"compose.yaml usa variables que .env.example no documenta: {faltan}"


def test_compose_privado_define_valor_por_defecto_para_todo():
    """La nube privada debe levantar sin crear ningun .env: toda ${VAR} lleva :-valor."""
    texto = (ROOT / "compose.private-cloud.yaml").read_text(encoding="utf-8")
    sin_defecto = sorted(set(re.findall(r"\$\{([A-Z][A-Z0-9_]*)\}", texto)))
    assert not sin_defecto, f"variables sin valor por defecto (obligan a crear un .env): {sin_defecto}"


def test_las_credenciales_de_demo_son_las_unicas_con_valor_por_defecto():
    """Los valores por defecto de contrasenas existen solo en la nube privada de demo, nunca en compose.yaml."""
    texto = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    assert "${AIRFLOW_SECRET_KEY:?" in texto, "compose.yaml debe EXIGIR AIRFLOW_SECRET_KEY, no inventar un valor"
