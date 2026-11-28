#!/usr/bin/env bash
# =============================================================================
# demo_private_cloud.sh — Guion de demostración de la nube privada (exposición).
#
#   ./scripts/demo_private_cloud.sh up         levanta todo (build incluido)
#   ./scripts/demo_private_cloud.sh run        corrida del pipeline y seguimiento
#   ./scripts/demo_private_cloud.sh scale 4    escala silver-worker a 4 réplicas
#   ./scripts/demo_private_cloud.sh 2pc after_decision|after_prepare
#   ./scripts/demo_private_cloud.sh dlq        mensaje envenenado -> dead-letter
#   ./scripts/demo_private_cloud.sh naming     Consul: páginas blancas y amarillas
#   ./scripts/demo_private_cloud.sh formats    JSON vs XML (XSD) vs SOAP
#   ./scripts/demo_private_cloud.sh down       detiene (conserva volúmenes)
# =============================================================================
set -euo pipefail
cd "$(dirname "$0")/.."

COMPOSE="docker compose -f compose.private-cloud.yaml"
API="${API:-http://localhost}"
RMQ="${RMQ:-http://localhost:15672}"
RMQ_AUTH="${RMQ_AUTH:-minsa:minsa}"

json() { python -c "import json,sys; print(json.dumps(json.load(sys.stdin), indent=2, ensure_ascii=False))"; }

follow_run() {
  local run_id="$1"
  echo ">> Siguiendo la corrida $run_id (línea de tiempo en vivo: $API/ws-demo/)"
  while true; do
    local body status
    body=$(curl -fsS "$API/api/v1/pipeline/runs/$run_id")
    status=$(echo "$body" | python -c "import json,sys; print(json.load(sys.stdin)['status'])")
    echo "$body" | python -c "
import json, sys
r = json.load(sys.stdin)
print('  estado:', r['status'], '|', ', '.join(f\"{s['step']}={s['status']}\" for s in r['steps']))"
    [[ "$status" != "running" ]] && break
    sleep 5
  done
}

case "${1:-}" in
  up)
    $COMPOSE up -d --build
    echo ">> Gateway: $API/ws-demo/ · API docs: $API/api/docs · RabbitMQ: $RMQ · Consul: http://localhost:8500"
    ;;
  run)
    run_id=$(curl -fsS -X POST "$API/api/v1/pipeline/runs" -H 'Content-Type: application/json' \
      -d "{\"with_ml\": ${WITH_ML:-false}}" | python -c "import json,sys; print(json.load(sys.stdin)['run_id'])")
    follow_run "$run_id"
    ;;
  scale)
    $COMPOSE up -d --no-recreate --scale silver-worker="${2:-4}" silver-worker
    $COMPOSE ps silver-worker
    ;;
  2pc)
    point="${2:-after_decision}"
    echo ">> Corrida con caída simulada del coordinador 2PC: $point"
    run_id=$(curl -fsS -X POST "$API/api/v1/pipeline/runs" -H 'Content-Type: application/json' \
      -d "{\"sources\": [\"sien_his\", \"renipress\"], \"fail_point\": \"$point\"}" \
      | python -c "import json,sys; print(json.load(sys.stdin)['run_id'])")
    echo ">> Esperando a que el gold-loader prepare y 'muera'..."
    for _ in $(seq 1 120); do
      n=$($COMPOSE exec -T postgres-dw psql -U minsa -d minsa_dw -tAc "SELECT count(*) FROM pg_prepared_xacts")
      if [[ "$n" -gt 0 ]]; then
        echo ">> Transacciones IN-DOUBT en el DWH (bloquean filas hasta resolverse):"
        $COMPOSE exec -T postgres-dw psql -U minsa -d minsa_dw -c "SELECT gid, prepared FROM pg_prepared_xacts"
        $COMPOSE exec -T postgres-catalog psql -U minsa -d minsa_catalog -c "SELECT gid, prepared FROM pg_prepared_xacts"
        $COMPOSE exec -T postgres-catalog psql -U minsa -d minsa_catalog -c "SELECT gid, decision, decided_at, completed_at FROM tx_decisions ORDER BY decided_at DESC LIMIT 3"
        break
      fi
      sleep 2
    done
    echo ">> La recuperación (cada 15 s, transacciones > 20 s) las resolverá; luego la corrida continúa."
    follow_run "$run_id"
    $COMPOSE exec -T postgres-catalog psql -U minsa -d minsa_catalog -c "SELECT gid, decision, coordinator, completed_at FROM tx_decisions ORDER BY decided_at DESC LIMIT 5"
    ;;
  dlq)
    echo ">> Publicando un comando envenenado (JSON inválido) en minsa.commands/silver.request.his"
    curl -fsS -u "$RMQ_AUTH" -H 'Content-Type: application/json' -X POST \
      "$RMQ/api/exchanges/%2F/minsa.commands/publish" \
      -d '{"properties":{},"routing_key":"silver.request.his","payload":"{esto no es json","payload_encoding":"string"}' | json
    sleep 3
    curl -fsS -u "$RMQ_AUTH" "$RMQ/api/queues/%2F/q.silver.dead" | python -c "
import json, sys; q = json.load(sys.stdin); print('  q.silver.dead mensajes:', q.get('messages'))"
    ;;
  naming)
    echo ">> Páginas blancas (catálogo por nombre):"; curl -fsS "$API/api/v1/services" | json
    echo ">> Resolver 'soap-service' por nombre:"; curl -fsS "$API/api/v1/services/soap-service" | json
    echo ">> Páginas amarillas (por capacidad: protocol:amqp):"; curl -fsS "$API/api/v1/services?tag=protocol:amqp" | json
    echo ">> DNS de Consul:"; $COMPOSE exec -T consul consul catalog services -tags
    ;;
  formats)
    echo ">> JSON:"; curl -fsS "$API/api/v1/periodos" | json
    echo ">> XML validado con XSD (Accept: application/xml):"; curl -fsS -H 'Accept: application/xml' "$API/api/v1/alertas" | head -30
    echo ">> WSDL:"; curl -fsS "$API/soap?wsdl" | head -15
    echo ">> SOAP vía Consul (api-service -> soap-service):"; curl -fsS "$API/api/v1/soap-demo/alertas" | json | head -20
    ;;
  down)
    $COMPOSE down
    ;;
  *)
    sed -n '3,15p' "$0"
    exit 1
    ;;
esac
