"""Higiene del repositorio: .gitattributes valido y .dockerignore que no rompe los builds."""
from __future__ import annotations

import fnmatch
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


# ── .gitattributes ───────────────────────────────────────────────────────────
def _reglas_gitattributes() -> list[tuple[str, list[str]]]:
    reglas = []
    for linea in (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if linea and not linea.startswith("#"):
            patron, *attrs = linea.split()
            reglas.append((patron, attrs))
    return reglas


def test_gitattributes_un_patron_por_linea_sin_sintaxis_inventada():
    """`*.sh|*.yml` o `*.{sh,yml}` NO son sintaxis valida de .gitattributes: se ignorarian en silencio."""
    for patron, _ in _reglas_gitattributes():
        assert "|" not in patron and "{" not in patron and "," not in patron, f"patron invalido: {patron}"


@pytest.mark.parametrize("patron", ["*.sh", "*.yml", "*.yaml", "*.conf", "*.json", "*.tf", "*.py", "Dockerfile"])
def test_gitattributes_fuerza_lf_en_lo_que_se_monta_o_ejecuta_en_linux(patron):
    reglas = dict(_reglas_gitattributes())
    assert patron in reglas, f"falta la regla {patron}"
    assert "eol=lf" in reglas[patron]


def test_gitattributes_declara_binarios():
    reglas = dict(_reglas_gitattributes())
    for patron in ("*.png", "*.pbix"):
        assert "binary" in reglas.get(patron, []), f"{patron} debe ser binary (nunca convertir finales de linea)"


# ── .dockerignore vs COPY ────────────────────────────────────────────────────
def _patrones_dockerignore(path: Path) -> list[str]:
    return [ln.strip().rstrip("/") for ln in path.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")]


def _origenes_copy(dockerfile: Path) -> list[str]:
    origenes = []
    for linea in dockerfile.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^COPY\s+(?:--\S+\s+)*(.+)$", linea.strip())
        if m:
            partes = m.group(1).split()
            origenes.extend(p.rstrip("/") for p in partes[:-1] if not p.startswith("--"))
    return origenes


def _excluido(ruta: str, patrones: list[str]) -> str | None:
    for p in patrones:
        if p.startswith("!"):
            continue
        if fnmatch.fnmatch(ruta, p) or ruta == p or ruta.startswith(p + "/"):
            return p
    return None


@pytest.mark.parametrize("dockerfile,contexto", [
    ("Dockerfile", "."),                       # imagen de Airflow (contexto = raiz)
    ("services/python.Dockerfile", "."),       # microservicios Python (contexto = raiz)
    ("tools/python/Dockerfile", "."),          # imagen de herramientas (contexto = raiz)
])
def test_dockerignore_no_excluye_lo_que_el_dockerfile_copia(dockerfile, contexto):
    """Regresion real: excluir `dags/` en .dockerignore rompia el build del Dockerfile raiz (COPY dags/)."""
    patrones = _patrones_dockerignore(ROOT / ".dockerignore")
    excluidos = {o: _excluido(o, patrones) for o in _origenes_copy(ROOT / dockerfile)}
    excluidos = {o: p for o, p in excluidos.items() if p}
    assert not excluidos, f"{dockerfile} copia rutas que .dockerignore excluye: {excluidos}"
