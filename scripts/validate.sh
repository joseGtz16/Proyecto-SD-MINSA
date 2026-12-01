#!/usr/bin/env bash
# Envoltorio: ejecuta el orquestador de validaciones con el Python del host (solo biblioteca estandar).
#   scripts/validate.sh fast|pr [--skip-builds] [--report RUTA]
set -euo pipefail
cd "$(dirname "$0")/.."

# En Windows, `python3` suele ser un alias de la Microsoft Store que existe pero no ejecuta nada:
# se prueba cada candidato de verdad en lugar de fiarse de `command -v`.
PY=""
for candidato in python3 python py; do
  if command -v "$candidato" >/dev/null 2>&1 && "$candidato" -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >/dev/null 2>&1; then
    PY="$candidato"; break
  fi
done
[ -n "$PY" ] || { echo "Se necesita Python >= 3.9 en el host (solo la biblioteca estandar)."; exit 2; }
exec "$PY" scripts/validate.py "$@"
