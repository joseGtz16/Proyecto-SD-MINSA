#!/usr/bin/env bash
# =============================================================================
# hybrid_sync.sh — Puente de NUBE HÍBRIDA entre Amazon S3 (pública) y SeaweedFS (privada).
#
#   ./scripts/hybrid_sync.sh pull  silver     # siembra la nube privada con el Silver de AWS
#   ./scripts/hybrid_sync.sh push  gold/ml    # publica resultados locales hacia AWS (bursting/backup)
#   ./scripts/hybrid_sync.sh pull  bronze/digemid/2026
#
# Ambos extremos hablan la MISMA API (S3), por eso basta un cliente (rclone) con dos
# remotos. Credenciales AWS: variables AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY.
# =============================================================================
set -euo pipefail

DIRECTION="${1:-}"
PREFIX="${2:-silver}"
BUCKET="${S3_BUCKET:-minsa-anemia-data-project-2026}"
PRIVATE_S3="${PRIVATE_S3:-http://host.docker.internal:8333}"
AWS_REGION="${AWS_DEFAULT_REGION:-us-east-1}"

if [[ "$DIRECTION" != "pull" && "$DIRECTION" != "push" ]]; then
  echo "uso: $0 pull|push [prefijo]" >&2
  exit 1
fi
: "${AWS_ACCESS_KEY_ID:?Define AWS_ACCESS_KEY_ID (nube pública)}"
: "${AWS_SECRET_ACCESS_KEY:?Define AWS_SECRET_ACCESS_KEY (nube pública)}"

if [[ "$DIRECTION" == "pull" ]]; then SRC="aws:$BUCKET/$PREFIX"; DST="privada:$BUCKET/$PREFIX"
else                                 SRC="privada:$BUCKET/$PREFIX"; DST="aws:$BUCKET/$PREFIX"; fi

echo ">> Sincronizando $SRC  ->  $DST"
docker run --rm --add-host=host.docker.internal:host-gateway \
  -e RCLONE_CONFIG_AWS_TYPE=s3 -e RCLONE_CONFIG_AWS_PROVIDER=AWS \
  -e RCLONE_CONFIG_AWS_ACCESS_KEY_ID="$AWS_ACCESS_KEY_ID" \
  -e RCLONE_CONFIG_AWS_SECRET_ACCESS_KEY="$AWS_SECRET_ACCESS_KEY" \
  -e RCLONE_CONFIG_AWS_REGION="$AWS_REGION" \
  -e RCLONE_CONFIG_PRIVADA_TYPE=s3 -e RCLONE_CONFIG_PRIVADA_PROVIDER=SeaweedFS \
  -e RCLONE_CONFIG_PRIVADA_ACCESS_KEY_ID=minsa -e RCLONE_CONFIG_PRIVADA_SECRET_ACCESS_KEY=minsa-secret \
  -e RCLONE_CONFIG_PRIVADA_ENDPOINT="$PRIVATE_S3" \
  rclone/rclone:1.68.1 sync --progress "$SRC" "$DST"
echo ">> Listo."
