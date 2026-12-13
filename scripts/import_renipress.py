"""Valida el corte local. Con --publish publica el NDJSON y fija el corte en Bronze."""
import argparse
import base64
import csv
import hashlib
import json
import re
from datetime import datetime, timezone

from aws_deploy import ROOT, config

FIELDS = set("COD_IPRESS NOMBRE CLASIFICACION CATEGORIA DEPARTAMENTO PROVINCIA DISTRITO UBIGEO "
             "DISA RED MICRORED ESTADO NORTE ESTE".split())


def convert(path):
    date = datetime.strptime(path.stem.upper(), "RENIPRESS_%d-%m-%Y").date()
    seen = set()
    lines = []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=";", strict=True)
        fields = reader.fieldnames or []
        if not FIELDS.issubset(fields) or len(set(fields)) != len(fields):
            raise ValueError("Cabecera RENIPRESS incompleta o duplicada")
        for row in reader:
            code = row["COD_IPRESS"]
            if (None in row or None in row.values() or not re.fullmatch(r"[0-9]{8}", code or "")
                    or code in seen):
                raise ValueError(f"Fila incompleta, codigo invalido o duplicado en linea {reader.line_num}")
            seen.add(code)
            row["__source_file"] = path.name
            lines.append(json.dumps(row, separators=(",", ":")).encode() + b"\n")
    if not lines:
        raise ValueError("CSV vacio")
    return date, len(lines), b"".join(lines)


def main():
    import boto3
    from botocore.exceptions import ClientError

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    path, = (ROOT / "datos_locales/renipress").glob("*.csv")
    date, count, body = convert(path)
    key = f"bronze/renipress/renipress_{date:%Y%m%d}.ndjson"
    digest = hashlib.sha256(body)
    checksum = base64.b64encode(digest.digest()).decode()
    print(key, count, digest.hexdigest())
    if not args.publish:
        return
    v, _ = config(ROOT / ".env")
    account = v["AWS_ACCOUNT_ID"]
    if boto3.client("sts").get_caller_identity()["Account"] != account:
        raise SystemExit("Cuenta incorrecta")
    s3 = boto3.client("s3", region_name=v["AWS_REGION"])
    dest = dict(Bucket=v["S3_BUCKET"], ExpectedBucketOwner=account)
    state_key = "bronze/_state/renipress.json"
    condition = {"IfNoneMatch": "*"}
    try:
        obj = s3.get_object(**dest, Key=state_key)
        previous = json.loads(obj["Body"].read())
        if previous.get("last_s3_key", "") > key:
            raise SystemExit("Hay un corte mas reciente en S3")
        condition = {"IfMatch": obj["ETag"]}
    except s3.exceptions.NoSuchKey:
        pass
    try:
        s3.put_object(**dest, Key=key, Body=body, ContentType="application/x-ndjson",
                      IfNoneMatch="*", ChecksumSHA256=checksum)
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "PreconditionFailed":
            raise
    head = s3.head_object(**dest, Key=key, ChecksumMode="ENABLED")
    if head.get("ChecksumSHA256") != checksum:
        raise SystemExit("El objeto remoto difiere del CSV convertido")
    state = dict(source_mode="manual", last_s3_key=key, total_records=count,
                 sha256=digest.hexdigest(), snapshot=date.isoformat(),
                 last_ingested=datetime.now(timezone.utc).isoformat())
    s3.put_object(**dest, Key=state_key, Body=json.dumps(state).encode(), ContentType="application/json", **condition)
    print("Bronze verificado")


if __name__ == "__main__":
    main()
