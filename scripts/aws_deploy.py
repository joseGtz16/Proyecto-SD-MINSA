"""Prepara Terraform desde .env sin guardar secretos en tfvars."""
import argparse
import ipaddress
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIELDS = {
    "aws_region": "AWS_REGION",
    "existing_data_bucket": "S3_BUCKET",
    "ec2_key_name": "EC2_KEY_NAME",
    "ec2_ami_id": "EC2_AMI_ID",
    "ssh_allowed_cidr": "SSH_ALLOWED_CIDR",
    "alert_email": "ALERT_EMAIL",
    "ses_sender_email": "SES_SENDER",
    "ses_recipient_email": "SES_RECIPIENT",
    "redshift_admin_username": "RDS_USER",
    "redshift_admin_password": "RDS_PASSWORD",
    "redshift_db_name": "RDS_DB",
    "ecr_repository": "ECR_REPOSITORY",
    "digemid_umbral_meses": "DIGEMID_UMBRAL_MESES",
    "anomaly_score_threshold": "ANOMALY_SCORE_THRESHOLD",
}


def config(path):
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        key, sep, value = line.partition("=")
        if sep and key.isidentifier():
            values[key] = re.split(r"\s+#", value, maxsplit=1)[0].strip().strip("'\"")
    required = set(FIELDS.values()) | {
        "AWS_ACCOUNT_ID", "TF_STATE_BUCKET", "AIRFLOW_SECRET_KEY", "AIRFLOW_ADMIN_PASSWORD",
    }
    missing = sorted(k for k in required if not values.get(k))
    if missing:
        raise SystemExit("Completa en .env: " + ", ".join(missing))
    account, region = values["AWS_ACCOUNT_ID"], values["AWS_REGION"]
    if not re.fullmatch(r"[0-9]{12}", account) or not re.fullmatch(r"[a-z]{2}-[a-z]+-\d+", region):
        raise SystemExit("Revisa AWS_ACCOUNT_ID y AWS_REGION")
    if values["TF_STATE_BUCKET"] == values["S3_BUCKET"]:
        raise SystemExit("Usa buckets separados para datos y estado")
    try:
        network = ipaddress.IPv4Network(values["SSH_ALLOWED_CIDR"])
        if network.prefixlen == 0:
            raise ValueError
    except ValueError:
        raise SystemExit("SSH_ALLOWED_CIDR debe ser una red IPv4 restringida") from None
    registry = f"{account}.dkr.ecr.{region}.amazonaws.com"
    if values.get("ECR_REGISTRY") and values["ECR_REGISTRY"] != registry:
        raise SystemExit("ECR_REGISTRY no coincide con la cuenta y la region")
    return values, registry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "bootstrap", "plan", "apply", "outputs", "plan-destroy", "destroy"])
    action = parser.parse_args().action
    values, registry = config(ROOT / ".env")
    if action == "check":
        print("Campos locales completos. Sin conexion a AWS.")
        return
    for tool in ("aws", "terraform"):
        if not shutil.which(tool):
            raise SystemExit(f"Falta {tool} en PATH")
    region = values["AWS_REGION"]
    env = dict(os.environ, AWS_REGION=region, AWS_DEFAULT_REGION=region)
    account = subprocess.check_output(
        ["aws", "sts", "get-caller-identity", "--query", "Account", "--output", "text"], env=env, text=True,
    ).strip()
    if account != values["AWS_ACCOUNT_ID"]:
        raise SystemExit("El perfil activo corresponde a otra cuenta")
    directory = ROOT / "terraform"
    bucket = values["TF_STATE_BUCKET"]

    def run(*args):
        subprocess.run(["terraform", *args], cwd=directory, env=env, check=True)

    if action == "bootstrap":
        directory /= "bootstrap"
        env.update(TF_VAR_state_bucket_name=bucket, TF_VAR_aws_region=region)
        run("init")
        run("apply")
        return
    if any(directory.glob("*.auto.tfvars*")) or any(directory.glob("terraform.tfvars*json")) or (
        directory / "terraform.tfvars"
    ).exists():
        raise SystemExit("Aparta los tfvars locales para evitar que sobrescriban .env")
    env.update({"TF_VAR_" + k: values[v] for k, v in FIELDS.items()})
    env.update(TF_VAR_ecr_registry=registry, TF_VAR_gemini_api_key=values.get("GEMINI_API_KEY", ""))
    subnets = [v.strip() for v in values.get("MOBILE_SUBNET_IDS", "").split(",") if v.strip()]
    env["TF_VAR_airflow_guest_cidr"] = values.get("AIRFLOW_GUEST_CIDR", "")
    env["TF_VAR_create_mobile_nat"] = values.get("CREATE_MOBILE_NAT", "false")
    env["TF_VAR_mobile_subnet_ids"] = json.dumps(subnets)
    run("init", f"-backend-config=bucket={bucket}", f"-backend-config=region={region}")
    if action == "outputs":
        run("output")
        return
    run("validate")
    if action == "plan-destroy":
        run("plan", "-destroy")
        return
    run(action)


if __name__ == "__main__":
    main()
