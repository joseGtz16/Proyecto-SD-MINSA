#!/usr/bin/env bash
# Ambos trabajos utilizan el mismo conjunto de parámetros y comprueban el backend.
set -euo pipefail
mode=${1:-plan}
case "$mode" in
  plan) ;;
  apply)
    if [[ ${GITHUB_EVENT_NAME:-} != workflow_dispatch || ${GITHUB_REF:-} != refs/heads/main ]]; then
      echo "El apply requiere la ejecución manual en main" >&2
      exit 1
    fi ;;
  *) echo "Usa plan o apply" >&2; exit 2 ;;
esac

cd "$(dirname "$0")/../terraform"
missing=()
for key in redshift_admin_password ec2_key_name ec2_ami_id ssh_allowed_cidr alert_email; do
  name="TF_VAR_$key"
  if [[ -z ${!name:-} ]]; then missing+=("$name"); fi
done
if (( ${#missing[@]} )); then
  printf '::error::Faltan parámetros de infraestructura: %s\n' "${missing[*]}" >&2
  exit 1
fi

# Los secrets ausentes llegan como cadenas vacías. Respetar los defaults de variables.tf.
for key in redshift_admin_username ecr_repository existing_data_bucket ses_sender_email ses_recipient_email; do
  name="TF_VAR_$key"
  if [[ -z ${!name:-} ]]; then unset "$name"; fi
done
if [[ -z ${TF_VAR_ecr_registry:-} ]]; then
  account=$(aws sts get-caller-identity --query Account --output text)
  export TF_VAR_ecr_registry="$account.dkr.ecr.$AWS_REGION.amazonaws.com"
fi

backend=()
if [[ -n ${STATE_BUCKET:-} ]]; then backend+=("-backend-config=bucket=$STATE_BUCKET"); fi
if [[ -n ${AWS_REGION:-} ]]; then backend+=("-backend-config=region=$AWS_REGION"); fi
terraform init -input=false "${backend[@]}"
terraform validate
if [[ $mode == plan ]]; then
  terraform plan -input=false -no-color
else
  terraform plan -input=false -no-color -out=tfplan
  terraform apply -input=false tfplan
fi
