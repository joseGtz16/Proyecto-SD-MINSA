#!/usr/bin/env bash
# Construye los artefactos de las 4 Lambdas Bronze + la Layer común en
# terraform/build/, aplanando common/ junto a cada handler. Opcionalmente
# actualiza el código de las funciones ya creadas por Terraform.
#   ./deploy_lambdas.sh            # solo construye los ZIP
#   ./deploy_lambdas.sh --update   # construye y hace aws lambda update-function-code
set -euo pipefail
cd "$(dirname "$0")/.."

BRONZE=src/01_bronze
BUILD=terraform/build
mkdir -p "$BUILD"
rm -rf "$BUILD"/_work && mkdir -p "$BUILD"/_work

echo "==> Construyendo Layer común (deps Python 3.11) ..."
rm -rf "$BUILD"/_layer && mkdir -p "$BUILD"/_layer/python
pip install -r "$BRONZE/layer/requirements.txt" -t "$BUILD"/_layer/python --quiet
( cd "$BUILD"/_layer && zip -qr "../layer.zip" python )

for SRC in cie10 renipress sien_his digemid; do
  echo "==> Empaquetando Lambda: $SRC"
  W="$BUILD/_work/$SRC"
  rm -rf "$W" && mkdir -p "$W"
  cp -r "$BRONZE/common/." "$W"/                 # config.py, storage/, utils/, audit/, sources/
  cp "$BRONZE/lambdas/$SRC/handler.py" "$W"/handler.py
  ( cd "$W" && zip -qr "$OLDPWD/$BUILD/$SRC.zip" . -x '*.pyc' '*__pycache__*' )
done

echo "ZIP generados en $BUILD:"; ls -1 "$BUILD"/*.zip

if [ "${1:-}" = "--update" ]; then
  for SRC in cie10 renipress sien_his digemid; do
    echo "==> aws lambda update-function-code minsa-bronze-$SRC"
    aws lambda update-function-code --function-name "minsa-bronze-$SRC" \
      --zip-file "fileb://$BUILD/$SRC.zip" >/dev/null
  done
fi
