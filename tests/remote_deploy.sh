#!/usr/bin/env bash
# Prueba local sin AWS, Docker ni acceso a un remoto Git.
# Se carga el script bajo prueba con una ruta calculada en tiempo de ejecucion.
# shellcheck source=deploy/airflow/remote_deploy.sh disable=SC1090
set -euo pipefail
script="$(cd "$(dirname "$0")/.." && pwd)/deploy/airflow/remote_deploy.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export HOME="$tmp" SHA=abc123 REPO_URL=https://example.invalid/minsa.git
unset APP_DIR COMPOSE_PROJECT_NAME
if ! command -v python3 >/dev/null; then
  python3() { python "$@"; }
fi
app="$HOME/Proyecto-SD-MINSA"
mkdir -p "$app"/{dags,src,.git}
touch "$app"/{.env,compose.yaml,dags/minsa_bronze_dag.py}
git() { :; }
sleep() { :; }
curl() { :; }
aws() { echo dummy; }
docker() {
  if [[ $1 == ps ]]; then
    echo "$stacks"
  elif [[ $1 == compose && $2 == config ]]; then
    echo '{"name":"minsa-anemia-data-pipeline"}'
  else
    echo "$PWD|${COMPOSE_PROJECT_NAME:-}|$*" >> "$tmp/actions"
  fi
}
stacks="$app|prueba"
(source "$script")
grep -Fq "$app|prueba|compose build" "$tmp/actions"
grep -Fq 'tag prueba-airflow-scheduler:latest prueba-airflow-scheduler:rollback' "$tmp/actions"
grep -Fq 'tag prueba-airflow-scheduler:latest dummy.dkr.ecr.us-east-1.amazonaws.com/minsa-airflow:abc123' "$tmp/actions"
: > "$tmp/actions"
stacks+=$'\n/otra|otra'
if (source "$script"); then exit 1; fi
stacks="$app|prueba"
mv "$app/.env" "$app/.env.bak"
if (source "$script"); then exit 1; fi
[[ ! -s "$tmp/actions" ]]
stacks=""
if (source "$script"); then exit 1; fi
mv "$app/.env.bak" "$app/.env"
mv "$app" "$HOME/minsa-anemia-data-pipeline"
(source "$script")
grep -Fq 'tag minsa-anemia-data-pipeline-airflow-scheduler:latest minsa-anemia-data-pipeline-airflow-scheduler:rollback' "$tmp/actions"
