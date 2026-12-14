#!/usr/bin/env bash
# Se ejecuta EN LA EC2 (como ubuntu) por AWS Systems Manager desde deploy_airflow.yml.
# Entradas: SHA (commit a desplegar) y REPO_URL. La configuracion y los secretos viven en el
# .env del servidor, que este script no toca ni regenera.
set -euo pipefail

APP_DIR="${APP_DIR:-$HOME/minsa-anemia-data-pipeline}"
SHA="${SHA:?falta SHA}"
REPO_URL="${REPO_URL:?falta REPO_URL}"

cd "$APP_DIR"
[ -f .env ] || { echo "No existe $APP_DIR/.env: no se despliega sin configuracion"; exit 1; }

# 1) Codigo exacto del commit (la copia inicial del servidor no tenia historial git)
git config --global --add safe.directory "$APP_DIR" || true
if [ ! -d .git ]; then
  git init -q
  git remote add origin "$REPO_URL"
fi
git fetch --depth 1 origin "$SHA"
git checkout -qf FETCH_HEAD
echo "Codigo en $(git rev-parse --short HEAD)"

# 2) Etiqueta de rollback real con la imagen actual
for s in airflow-init airflow-webserver airflow-scheduler; do
  docker tag "minsa-anemia-data-pipeline-${s}:latest" "minsa-anemia-data-pipeline-${s}:rollback" 2>/dev/null || true
done

# 3) Reconstruir y reiniciar (dags/src se montan como volumen; pip nuevos exigen rebuild)
docker compose pull nginx postgres
docker compose build airflow-init airflow-webserver airflow-scheduler
docker compose up -d --no-deps --force-recreate airflow-webserver airflow-scheduler nginx

# 4) Health check con reintentos; si falla, rollback
ok=""
for i in $(seq 1 15); do
  sleep 20
  echo "Intento $i: airflow dags list"
  docker compose exec -T airflow-webserver airflow dags list >/dev/null || { echo "dags list fallo"; continue; }
  curl -fsk https://localhost/health >/dev/null || { echo "health fallo"; continue; }
  ok="1"; break
done
if [ -z "$ok" ]; then
  echo "Health check FALLO: logs y rollback"
  docker compose logs --tail=100 airflow-webserver airflow-scheduler || true
  for s in airflow-init airflow-webserver airflow-scheduler; do
    docker tag "minsa-anemia-data-pipeline-${s}:rollback" "minsa-anemia-data-pipeline-${s}:latest" 2>/dev/null || true
  done
  docker compose up -d --no-deps --force-recreate airflow-webserver airflow-scheduler nginx
  exit 1
fi

# 5) Publicar la imagen para AWS Batch (:latest y un tag inmutable con el SHA)
set -a; . ./.env; set +a
REGION="${AWS_REGION:-us-east-1}"
REGISTRY="$(aws sts get-caller-identity --query Account --output text).dkr.ecr.${REGION}.amazonaws.com"
aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$REGISTRY"
SRC_IMAGE="minsa-anemia-data-pipeline-airflow-scheduler:latest"
docker tag "$SRC_IMAGE" "$REGISTRY/minsa-airflow:latest"
docker tag "$SRC_IMAGE" "$REGISTRY/minsa-airflow:$SHA"
docker push "$REGISTRY/minsa-airflow:latest"
docker push "$REGISTRY/minsa-airflow:$SHA"

docker system prune -f >/dev/null && docker builder prune -f >/dev/null
echo "Despliegue OK en $SHA"
