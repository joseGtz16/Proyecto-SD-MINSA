#!/usr/bin/env bash
# Genera un certificado TLS AUTOFIRMADO para la IP pública del EC2 (sin dominio).
# Let's Encrypt no emite certificados para direcciones IP, así que usamos openssl.
# Ejecutar EN el EC2:  sudo ./setup_ssl.sh [IP_PUBLICA]
set -euo pipefail

EC2_PUBLIC_IP="${1:-$(curl -s http://169.254.169.254/latest/meta-data/public-ipv4 || true)}"
if [ -z "${EC2_PUBLIC_IP}" ]; then
  echo "No se pudo determinar la IP pública. Úsalo así: sudo ./setup_ssl.sh <IP>"; exit 1
fi

sudo mkdir -p /etc/ssl/private /etc/ssl/certs
sudo openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
  -keyout /etc/ssl/private/airflow.key \
  -out /etc/ssl/certs/airflow.crt \
  -subj "/CN=${EC2_PUBLIC_IP}/O=MINSA-Pipeline/C=PE"

echo "Certificado autofirmado generado para ${EC2_PUBLIC_IP}."
# El TLS lo termina el contenedor nginx de compose.yaml, que monta estos dos archivos. NO se usa un nginx del host.
echo "Reinicia nginx:  docker compose restart nginx"

# Aviso: un proceso del HOST (p. ej. un nginx instalado por apt) que ocupe los puertos 80/443 impide que arranque el
# contenedor. docker-proxy es el propio Docker publicando el puerto del contenedor y es lo esperado.
if command -v ss >/dev/null 2>&1; then
  OCUPANTES="$(ss -ltnpH '( sport = :80 or sport = :443 )' 2>/dev/null | grep -v -E 'docker-proxy|dockerd' || true)"
  if [ -n "$OCUPANTES" ]; then
    echo "AVISO: hay procesos del host escuchando en 80/443; el contenedor nginx no podra publicar esos puertos:" >&2
    echo "$OCUPANTES" >&2
  fi
fi
echo "Acceso: https://${EC2_PUBLIC_IP}  (acepta la advertencia del navegador)"
