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
echo "Reinicia nginx:  docker compose restart nginx   (o sudo systemctl reload nginx)"
echo "Acceso: https://${EC2_PUBLIC_IP}  (acepta la advertencia del navegador)"
