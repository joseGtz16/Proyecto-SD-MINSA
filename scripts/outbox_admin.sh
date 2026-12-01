#!/usr/bin/env bash
# Administra las filas `dead` del outbox del catalogo (mensajes que no se pudieron construir tras varios intentos).
#
#   scripts/outbox_admin.sh list                         # filas dead sin resolver, con su ultimo error
#   scripts/outbox_admin.sh requeue <id> "<motivo>"      # reinicia intentos: el relay vuelve a intentar publicarla
#   scripts/outbox_admin.sh discard <id> "<motivo>"      # la descarta; el motivo queda registrado en `resolution`
#
# Una fila pasa a `dead` tras OUTBOX_MAX_ATTEMPTS (5) fallos al CONSTRUIR el mensaje (JSON invalido, contrato roto).
# Los fallos del broker (RabbitMQ caido) NO la matan: se reintentan sin contar intentos.
#
# Antes de `requeue`, CORRIGE la causa (el campo `body` de la fila): reencolar un mensaje roto solo lo devuelve a dead.
# Variables: COMPOSE_FILE (por defecto compose.private-cloud.yaml), COMPOSE_PROJECT (opcional, -p).
set -euo pipefail
cd "$(dirname "$0")/.."

COMPOSE_FILE="${COMPOSE_FILE:-compose.private-cloud.yaml}"
COMPOSE=(docker compose -f "$COMPOSE_FILE")
[ -n "${COMPOSE_PROJECT:-}" ] && COMPOSE=(docker compose -p "$COMPOSE_PROJECT" -f "$COMPOSE_FILE")

psql_catalogo() {
  "${COMPOSE[@]}" exec -T postgres-catalog psql -U minsa -d minsa_catalog -v ON_ERROR_STOP=1 "$@"
}

solo_entero() {
  case "$1" in ''|*[!0-9]*) echo "El id debe ser un numero entero: '$1'" >&2; exit 2 ;; esac
}

uso() {
  sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
  exit 2
}

accion="${1:-}"
case "$accion" in
  list)
    psql_catalogo -c "SELECT id, routing_key, attempts, dead_at, left(last_error, 100) AS ultimo_error
                      FROM outbox WHERE dead_at IS NOT NULL AND resolution IS NULL ORDER BY id"
    ;;
  requeue|discard)
    id="${2:-}"; motivo="${3:-}"
    [ -n "$id" ] && [ -n "$motivo" ] || uso
    solo_entero "$id"
    if [ "$accion" = requeue ]; then
      etiqueta="requeued: $motivo"
      sql="UPDATE outbox SET attempts = 0, dead_at = NULL, last_error = NULL, resolution = :'etq'
           WHERE id = :'id'::bigint AND dead_at IS NOT NULL AND resolution IS NULL RETURNING id"
    else
      etiqueta="discarded: $motivo"
      sql="UPDATE outbox SET resolution = :'etq', published_at = NULL
           WHERE id = :'id'::bigint AND dead_at IS NOT NULL AND resolution IS NULL RETURNING id"
    fi
    # Los valores van como VARIABLES de psql (:'x'), nunca concatenados en el SQL: el motivo es texto libre.
    # -q: sin la etiqueta de comando ("UPDATE 0"); sin ella una fila inexistente parecia un exito.
    filas="$(printf '%s\n' "$sql" | psql_catalogo -q -tA -v "id=$id" -v "etq=$etiqueta" | head -1)"
    [ -n "$filas" ] || { echo "No hay una fila dead sin resolver con id=$id" >&2; exit 1; }
    echo "OK: fila $id -> $etiqueta"
    ;;
  *) uso ;;
esac
