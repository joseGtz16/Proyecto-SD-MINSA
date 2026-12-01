"""La matriz de cobertura de validadores (scripts/validate.py) cubre cada tipo de archivo del repositorio.

El enforcement sobre los archivos REALES lo hace `scripts/validate.py` (paso `cobertura`, con `git ls-files`).
Aqui se prueba la logica de la matriz con rutas representativas, incluido el caso negativo.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import validate  # noqa: E402  (scripts/validate.py: importable sin efectos secundarios)


@pytest.mark.parametrize("ruta,esperado", [
    ("services/common/minsa_dist/pipeline.py", ["ast", "ruff"]),
    ("scripts/demo_private_cloud.sh", ["bash-n", "shellcheck"]),
    ("terraform/modules/iam/main.tf", ["terraform"]),
    ("Dockerfile", ["hadolint"]),
    ("services/python.Dockerfile", ["hadolint"]),
    ("services/realtime-gateway/Dockerfile", ["hadolint"]),
    ("nginx/private-cloud.conf", ["nginx-t"]),
    ("k8s/base/apis.yaml", ["yaml"]),
    ("contracts/events/envelope.schema.json", ["json"]),
    ("sql/ddl/01_dimensiones.sql", ["pytest"]),
    ("mobile/App.tsx", ["tsc"]),
    ("mobile/lib/api.ts", ["tsc"]),
])
def test_asigna_validadores(ruta, esperado):
    assert validate.validators_for(ruta) == esperado


@pytest.mark.parametrize("ruta", ["README.md", "docs/diagramas/arquitectura.png", "power_bi/BI_Dashboards_Grupo_5.pbix",
                                  ".gitignore", "terraform/build/.gitkeep"])
def test_los_archivos_sin_validador_estan_justificados(ruta):
    assert validate.allowlist_reason(ruta), f"{ruta} no tiene validador ni motivo documentado"


def test_un_tipo_desconocido_se_reporta_como_hueco():
    """Si alguien anade `datos.xyz` sin validador ni excepcion, la cobertura debe fallar."""
    cubiertos, huecos = validate.coverage(["a.py", "datos.xyz", "README.md"])
    assert huecos == ["datos.xyz"] and "a.py" in cubiertos


def test_la_tabla_no_tiene_patrones_vacios():
    for patron, validadores in validate.FILE_RULES:
        assert patron and validadores, f"regla invalida: {patron!r} -> {validadores!r}"
    for patron, motivo in validate.ALLOWLIST:
        assert patron and motivo, f"excepcion sin motivo: {patron!r}"
