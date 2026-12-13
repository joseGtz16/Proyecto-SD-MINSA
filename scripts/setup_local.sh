#!/usr/bin/env bash
# Levanta el stack local (Airflow + Postgres + nginx) con Docker Compose.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
  echo "Creando .env desde .env.example ..."
  cp .env.example .env
  ADMIN=$(python3 -c 'import secrets; print(secrets.token_hex(24))')
  sed -i "s/^AIRFLOW_ADMIN_PASSWORD=.*/AIRFLOW_ADMIN_PASSWORD=${ADMIN}/" .env
  # Generar una AIRFLOW_SECRET_KEY aleatoria
  KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
  sed -i "s/^AIRFLOW_SECRET_KEY=.*/AIRFLOW_SECRET_KEY=${KEY}/" .env
  echo "  -> Completa AWS_*, S3_BUCKET y RDS_* en .env antes de continuar."
fi

mkdir -p logs plugins
echo "Construyendo imagen y levantando contenedores ..."
docker compose up -d --build
echo "Listo. Airflow local detrás de nginx (https) o en http://localhost:8080 si expones el puerto en dev."
