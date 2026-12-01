#!/usr/bin/env python3
"""Falla si alguna imagen de herramienta no esta fijada por digest (@sha256:...).

Revisa `image:` en tools/docker-compose.tools.yml y los `FROM` de tools/*/Dockerfile. Asi la reproducibilidad no
depende de que Dependabot se adelante: un tag suelto (p. ej. node:20-alpine) cambia sin avisar y rompe la
build "de la nada". Solo biblioteca estandar; sin efectos secundarios al importarse.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL_BUILD = re.compile(r"^minsa-tools-")          # imagen local construida desde tools/*/Dockerfile
PINNED = re.compile(r"@sha256:[0-9a-f]{64}$")


def check(root: Path = ROOT) -> list[str]:
    """Devuelve la lista de problemas (vacia si todo esta fijado)."""
    problemas: list[str] = []
    compose = root / "tools" / "docker-compose.tools.yml"
    for n, linea in enumerate(compose.read_text(encoding="utf-8").splitlines(), 1):
        m = re.match(r"^\s+image:\s*(\S+)", linea)
        if not m:
            continue
        img = m.group(1)
        if LOCAL_BUILD.match(img) or PINNED.search(img):
            continue
        problemas.append(f"{compose.relative_to(root)}:{n}: {img} sin digest")
    for df in sorted((root / "tools").glob("*/Dockerfile")):
        for n, linea in enumerate(df.read_text(encoding="utf-8").splitlines(), 1):
            m = re.match(r"^FROM\s+(\S+)", linea)
            if m and not PINNED.search(m.group(1)):
                problemas.append(f"{df.relative_to(root)}:{n}: FROM {m.group(1)} sin digest")
    return problemas


def main() -> int:
    problemas = check()
    for p in problemas:
        print("SIN DIGEST:", p)
    if problemas:
        print(f"check_tool_digests: {len(problemas)} imagen(es) sin fijar por digest")
        return 1
    print("check_tool_digests: OK (todas las imagenes de herramientas estan fijadas por digest)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
