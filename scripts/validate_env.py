#!/usr/bin/env python3
"""Valida el entorno (.env) de un despliegue de la nube privada.

    python scripts/validate_env.py                      # avisa (WARN) de valores de demostracion
    python scripts/validate_env.py --public             # FALLA si algo sigue con su valor de demostracion
    python scripts/validate_env.py --env-file prod.env --public

Los valores por defecto se LEEN de compose.private-cloud.yaml (`${VAR:-valor}`), asi esta validacion no puede
desincronizarse del compose. Solo biblioteca estandar; sin efectos secundarios al importarse.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "compose.private-cloud.yaml"
SENSIBLE = re.compile(r"(PASSWORD|SECRET|_KEY)$")
PRODUCCION_EXIGE = {            # variable -> (valor exigido, motivo)
    "AUTH_ENABLED": ("true", "sin autenticacion cualquiera puede lanzar corridas y leer resultados"),
}
PRODUCCION_PROHIBE = {          # variable -> (valor prohibido, motivo)
    "ENABLE_FAULT_INJECTION": ("true", "permite apagar un gold-loader con un POST (demo del 2PC)"),
}


def defaults_del_compose(path: Path = COMPOSE) -> dict[str, str]:
    """{VAR: valor por defecto} de las `${VAR:-valor}` del compose."""
    out: dict[str, str] = {}
    for var, valor in re.findall(r"\$\{([A-Z][A-Z0-9_]*):-([^}]*)\}", path.read_text(encoding="utf-8")):
        out.setdefault(var, valor)
    return out


def leer_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if path.exists():
        for linea in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\s*([A-Z][A-Z0-9_]*)\s*=\s*(.*?)\s*$", linea)
            if m and not linea.lstrip().startswith("#"):
                env[m.group(1)] = m.group(2).strip("\"'")
    return env


def revisar(env: dict[str, str], defaults: dict[str, str]) -> list[tuple[str, str]]:
    """Devuelve [(variable, problema)]: sensibles sin definir o con el valor de demostracion."""
    problemas: list[tuple[str, str]] = []
    for var, defecto in sorted(defaults.items()):
        if not SENSIBLE.search(var) or not defecto:
            continue
        valor = env.get(var)
        if valor is None:
            problemas.append((var, f"sin definir: se usara el valor de demostracion {defecto!r}"))
        elif valor == defecto:
            problemas.append((var, f"igual al valor de demostracion {defecto!r}"))
    for var, (exigido, motivo) in PRODUCCION_EXIGE.items():
        if env.get(var, defaults.get(var, "")).lower() != exigido:
            problemas.append((var, f"debe ser {exigido!r}: {motivo}"))
    for var, (prohibido, motivo) in PRODUCCION_PROHIBE.items():
        if env.get(var, defaults.get(var, "")).lower() == prohibido:
            problemas.append((var, f"no debe ser {prohibido!r} en un despliegue publico: {motivo}"))
    return problemas


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--env-file", default=str(ROOT / ".env"))
    ap.add_argument("--public", action="store_true", help="despliegue expuesto: los problemas son errores")
    args = ap.parse_args(argv)

    problemas = revisar(leer_env(Path(args.env_file)), defaults_del_compose())
    etiqueta = "ERROR" if args.public else "AVISO"
    for var, texto in problemas:
        print(f"{etiqueta}: {var}: {texto}")
    if not problemas:
        print("validate_env: OK")
    return 1 if (problemas and args.public) else 0


if __name__ == "__main__":
    sys.exit(main())
