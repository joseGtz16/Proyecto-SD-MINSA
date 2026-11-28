#!/usr/bin/env bash
# ============================================================================
# deploy_mobile_api.sh — Empaqueta la Lambda mobile_api para Terraform.
# (Script NUEVO: no modifica deploy_lambdas.sh existente.)
#
# Produce en terraform/build/:
#   mobile_api.zip        -> handler.py
#   mobile_api_layer.zip  -> layer con psycopg2 compilado para Amazon Linux
#                            (pip --platform manylinux2014_x86_64)
#
# Uso:   bash scripts/deploy_mobile_api.sh
# Luego: cd terraform && terraform apply
# ============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$ROOT/src/01_bronze/lambdas/mobile_api"
BUILD="$ROOT/terraform/build"
WORK="$BUILD/_mobile_api"

mkdir -p "$BUILD"
rm -rf "$WORK" "$BUILD/mobile_api.zip" "$BUILD/mobile_api_layer.zip"

# 1) ZIP del código (solo handler.py; boto3 viene en el runtime)
echo ">> Empaquetando mobile_api.zip"
(cd "$SRC" && zip -q -9 "$BUILD/mobile_api.zip" handler.py)

# 2) Layer con psycopg2 para Amazon Linux (Lambda python3.11 x86_64)
echo ">> Construyendo layer psycopg2 (manylinux2014_x86_64)"
mkdir -p "$WORK/python"
pip install \
  --platform manylinux2014_x86_64 \
  --implementation cp --python-version 3.11 \
  --only-binary=:all: \
  --target "$WORK/python" \
  -r "$SRC/requirements.txt"
(cd "$WORK" && zip -q -r9 "$BUILD/mobile_api_layer.zip" python)
rm -rf "$WORK"

echo ">> Listo:"
ls -lh "$BUILD/mobile_api.zip" "$BUILD/mobile_api_layer.zip"
echo ">> Ahora: cd terraform && terraform apply"
