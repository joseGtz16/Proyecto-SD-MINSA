#!/usr/bin/env python3
"""Orquestador de validaciones por niveles: fast | pr | integration | release.

    scripts/validate.sh fast                 # segundos: sintaxis por archivo, EOL, lint, secretos
    scripts/validate.sh pr                   # + tipos, pruebas, IaC, manifiestos, builds, auditorias
    scripts/validate.sh pr --skip-builds     # igual, sin construir las imagenes Docker
    scripts/validate.sh fast --report informe_validacion.md

Cada herramienta corre en SU contenedor (tools/docker-compose.tools.yml), fijado por digest; el repo se monta
de solo lectura. Solo se necesita Python (biblioteca estandar) y Docker en el host.

La tabla FILE_RULES es la UNICA fuente de verdad de "que valida a cada tipo de archivo"; la prueba
tests/unit/test_validation_coverage.py falla si un archivo rastreado no esta cubierto ni en ALLOWLIST.
Este modulo es importable sin efectos secundarios (no ejecuta nada hasta llamar a main()).
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPOSE_TOOLS = ["docker", "compose", "-f", "tools/docker-compose.tools.yml"]

PASS, FAIL, WARN, SKIP = "PASS", "FAIL", "WARN", "SKIP"

# ── Que valida a cada archivo ─────────────────────────────────────────────────
# (patron glob sobre la ruta relativa con "/" | validadores). El primer patron que coincide gana.
FILE_RULES: list[tuple[str, list[str]]] = [
    ("*.py", ["ast", "ruff"]),
    ("*.sh", ["bash-n", "shellcheck"]),
    ("*.json", ["json"]),
    (".github/workflows/*.yml", ["yaml", "actionlint"]),
    ("*.yml", ["yaml"]),
    ("*.yaml", ["yaml"]),
    ("*.toml", ["toml"]),
    ("*.xml", ["xml"]),
    ("*.xsd", ["xml"]),
    ("*.wsdl", ["xml"]),
    ("pytest.ini", ["ini"]),
    ("deploy/private-cloud/aws/config", ["ini"]),
    ("*.js", ["node-check"]),
    ("*.ts", ["tsc"]),
    ("*.tsx", ["tsc"]),
    ("*.tf", ["terraform"]),
    ("*.tfvars", ["terraform"]),
    ("terraform/terraform.tfvars.example", ["terraform"]),
    ("*.hcl", ["terraform"]),
    ("*.env.example", ["validate-env"]),
    (".env.example", ["validate-env"]),
    ("Dockerfile", ["hadolint"]),
    ("*/Dockerfile", ["hadolint"]),
    ("*.dockerfile", ["hadolint"]),
    ("*.Dockerfile", ["hadolint"]),
    ("nginx/*.conf", ["nginx-t"]),
    ("deploy/private-cloud/rabbitmq/*.conf", ["integration"]),     # lo carga RabbitMQ al arrancar
    ("sql/ddl/*.sql", ["pytest"]),                                 # tests/unit/test_ddl.py
    ("sql/catalog/*.sql", ["integration"]),                        # se aplica a un Postgres real
    ("sql/diagnostics/*.sql", ["integration"]),
    ("tests/fixtures/*.sql", ["integration"]),                     # instantanea historica: la aplica test_catalog_migration
    ("requirements*.txt", ["pip-audit"]),
    ("*/requirements*.txt", ["pip-audit"]),
    ("*.lock", ["yarn-frozen"]),
]

# Archivos SIN validador automatico, cada uno con su motivo. Todo lo demas debe estar en FILE_RULES.
ALLOWLIST: list[tuple[str, str]] = [
    ("*.md", "documentacion (texto)"),
    ("*.html", "recurso estatico"),
    ("*.png", "imagen"),
    ("*.jpg", "imagen"),
    ("*.ico", "imagen"),
    ("*.gif", "imagen"),
    ("*.pbix", "binario de Power BI"),
    ("*.pptx", "binario de PowerPoint"),
    ("*.parquet", "dato binario"),
    ("*.gitkeep", "marcador de directorio vacio"),
    (".gitignore", "higiene del repositorio"),
    (".dockerignore", "higiene del repositorio"),
    ("*/.dockerignore", "higiene del repositorio"),
    (".gitattributes", "higiene del repositorio (la valida test_repo_hygiene)"),
    (".editorconfig", "higiene del repositorio"),
    ("*.txt", "lista de dependencias o texto plano"),
]

EXCLUDE_FROM_SCOPE = ("docs/benchmarks/*", "mobile/node_modules/*", "*/node_modules/*")


def _match(path: str, pattern: str) -> bool:
    return fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(Path(path).name, pattern)


def validators_for(path: str) -> list[str]:
    for pattern, validators in FILE_RULES:
        if _match(path, pattern):
            return validators
    return []


def allowlist_reason(path: str) -> str | None:
    for pattern, reason in ALLOWLIST:
        if _match(path, pattern):
            return reason
    return None


def coverage(paths: list[str]) -> tuple[list[str], list[str]]:
    """(cubiertos, sin_cubrir): sin_cubrir = sin validador y fuera de la lista de excepciones."""
    cubiertos, huecos = [], []
    for p in paths:
        if any(fnmatch.fnmatch(p, ex) for ex in EXCLUDE_FROM_SCOPE):
            continue
        (cubiertos if validators_for(p) or allowlist_reason(p) else huecos).append(p)
    return cubiertos, huecos


# ── Infraestructura ───────────────────────────────────────────────────────────
@dataclass
class Result:
    scope: str          # ruta de un archivo o "<proyecto>"
    validator: str
    status: str
    detail: str = ""


def _env() -> dict:
    env = dict(os.environ)
    env["MSYS_NO_PATHCONV"] = "1"        # Git Bash: no convertir rutas de contenedor (/work) a rutas de Windows
    return env


def run(cmd: list[str], stdin: str | None = None, timeout: int = 1800) -> subprocess.CompletedProcess:
    """Ejecuta un comando. La entrada se pasa como BYTES: con text=True, Python en Windows traduce
    "\n" a "\r\n" al escribir en el pipe y reintroduce justo el CRLF que se quiso normalizar."""
    p = subprocess.run(cmd, cwd=ROOT, input=stdin.encode("utf-8") if stdin is not None else None,
                       capture_output=True, timeout=timeout, env=_env())
    return subprocess.CompletedProcess(cmd, p.returncode, p.stdout.decode("utf-8", "replace"),
                                       p.stderr.decode("utf-8", "replace"))


_BUILT: set[str] = set()


def _ensure_built(service: str) -> None:
    """Construye la imagen de la herramienta ANTES de usarla (en CI no existe). Asi el `run` posterior,
    que recibe datos por stdin, no mezcla su salida con la del build."""
    if service in _BUILT or service not in ("python", "airflow"):
        return
    # `python` se construye desde tools/python/Dockerfile; `airflow` es una imagen fijada por digest que hay que descargar.
    accion = "build" if service == "python" else "pull"
    p = run([*COMPOSE_TOOLS, accion, service])
    if p.returncode != 0:
        raise RuntimeError(f"no se pudo preparar la imagen de herramientas '{service}' ({accion}): {_tail(p.stderr + p.stdout)}")
    _BUILT.add(service)


def tool(service: str, entrypoint: str, *args: str, stdin: str | None = None, extra: list[str] | None = None,
         timeout: int = 1800) -> subprocess.CompletedProcess:
    _ensure_built(service)
    cmd = [*COMPOSE_TOOLS, "run", "--rm", "-T", *(extra or []), "--entrypoint", entrypoint, service, *args]
    return run(cmd, stdin=stdin, timeout=timeout)


def tracked_files() -> list[str]:
    out = run(["git", "ls-files", "--cached", "--others", "--exclude-standard"]).stdout
    files = [line.strip() for line in out.splitlines() if line.strip()]
    return sorted(f for f in files if (ROOT / f).is_file() and not any(fnmatch.fnmatch(f, ex) for ex in EXCLUDE_FROM_SCOPE))


_RUIDO = ("Container ", "Image ", "Network ", "Pull complete", "Extracting", "Pulling", "Waiting", "Download complete",
          "Verifying Checksum", "Digest:", "Status:")


def _tail(text: str, n: int = 6) -> str:
    """Ultimas lineas utiles de una salida, sin el ruido de descarga/arranque de Docker Compose."""
    lines = [ln for ln in text.strip().splitlines()
             if ln.strip() and not any(r in ln for r in _RUIDO)]
    return " | ".join(lines[-n:])[:600]


# ── Pasos ─────────────────────────────────────────────────────────────────────
# Cada paso recibe el contexto y devuelve una lista de Result.

def step_eol(ctx) -> list[Result]:
    """El INDICE de git no debe contener CRLF: es lo que reciben CI, EC2 y los clones.
    (Que el arbol de trabajo de Windows tenga CRLF por core.autocrlf es normal y no se juzga.)"""
    out = run(["git", "ls-files", "--eol"]).stdout
    malos = []
    for line in out.splitlines():
        meta, _, path = line.partition("\t")
        if meta.split()[0] in ("i/crlf", "i/mixed"):
            malos.append(path)
    if malos:
        return [Result(p, "eol", FAIL, "el indice contiene CRLF") for p in malos]
    return [Result("<proyecto>", "eol", PASS, "ningun archivo del indice tiene CRLF")]


def step_digests(ctx) -> list[Result]:
    sys.path.insert(0, str(ROOT / "scripts"))
    import check_tool_digests
    problemas = check_tool_digests.check(ROOT)
    if problemas:
        return [Result("tools/docker-compose.tools.yml", "tool-digests", FAIL, pr) for pr in problemas]
    return [Result("<proyecto>", "tool-digests", PASS, "todas las imagenes de herramientas fijadas por digest")]


def step_syntax(ctx) -> list[Result]:
    targets = [f for f in ctx.files if Path(f).suffix.lower() in (".py", ".json", ".yml", ".yaml", ".toml", ".xml", ".xsd", ".wsdl", ".sh", ".ini")
               or f == "deploy/private-cloud/aws/config"]
    p = tool("python", "python", "scripts/check_syntax.py", stdin="\n".join(targets))
    if p.returncode != 0:
        return [Result("<proyecto>", "syntax", FAIL, _tail(p.stderr))]
    try:
        data = json.loads(p.stdout[p.stdout.index("["):p.stdout.rindex("]") + 1])
    except ValueError:
        return [Result("<proyecto>", "syntax", FAIL, f"salida no JSON. stdout={p.stdout[:200]!r} stderr={_tail(p.stderr)}")]
    return [Result(r["file"], r["validator"], PASS if r["ok"] else FAIL, r["detail"]) for r in data]


def step_ruff(ctx) -> list[Result]:
    py = [f for f in ctx.files if f.endswith(".py")]
    p = tool("python", "ruff", "check", "--no-cache", "--output-format", "json", *py)
    try:
        issues = json.loads(p.stdout or "[]")
    except ValueError:
        return [Result("<proyecto>", "ruff", FAIL, _tail(p.stdout + p.stderr))]
    por_archivo: dict[str, list[str]] = {}
    for it in issues:
        rel = os.path.relpath(it["filename"], "/work").replace("\\", "/")
        por_archivo.setdefault(rel, []).append(f'{it["code"]}@{it["location"]["row"]}')
    return [Result(f, "ruff", FAIL if f in por_archivo else PASS, ", ".join(por_archivo.get(f, [])[:6])) for f in py]


def _lf(path: str) -> str:
    """Contenido del archivo con finales de linea LF (lo que reciben CI/EC2/clones; ver check_syntax.py)."""
    return (ROOT / path).read_bytes().decode("utf-8").replace("\r\n", "\n")


def step_shellcheck(ctx) -> list[Result]:
    sh = [f for f in ctx.files if f.endswith(".sh")]
    out: list[Result] = []
    for f in sh:       # uno a uno: el resultado queda por archivo
        p = tool("shellcheck", "shellcheck", "-f", "json", "--severity=warning", "-", stdin=_lf(f))
        try:
            c = json.loads(p.stdout or "[]")
        except ValueError:
            out.append(Result(f, "shellcheck", FAIL, _tail(p.stdout + p.stderr)))
            continue
        out.append(Result(f, "shellcheck", FAIL if c else PASS, ", ".join(f'SC{x["code"]}@{x["line"]}' for x in c[:6])))
    return out


def step_hadolint(ctx) -> list[Result]:
    dfs = [f for f in ctx.files if validators_for(f) == ["hadolint"]]
    out: list[Result] = []
    for f in dfs:
        p = tool("hadolint", "hadolint", "--format", "json", "--failure-threshold", "error", "-", stdin=_lf(f))
        try:
            issues = json.loads(p.stdout or "[]")
        except ValueError:
            out.append(Result(f, "hadolint", FAIL, _tail(p.stdout + p.stderr)))
            continue
        errores = [i for i in issues if i.get("level") == "error"]
        out.append(Result(f, "hadolint", FAIL if errores else PASS,
                          ", ".join(f'{i["code"]}@{i["line"]}' for i in errores[:6])
                          + (f" (+{len(issues) - len(errores)} avisos no bloqueantes)" if issues and not errores else "")))
    return out


def step_node_check(ctx) -> list[Result]:
    js = [f for f in ctx.files if f.endswith(".js")]
    out: list[Result] = []
    for f in js:
        p = tool("node", "node", "--check", f)
        out.append(Result(f, "node-check", PASS if p.returncode == 0 else FAIL, _tail(p.stderr)))
    return out


def step_gitleaks(ctx) -> list[Result]:
    p = tool("gitleaks", "gitleaks", "detect", "--no-git", "--source", "/work", "--no-banner", "--redact",
             "--config", "/work/.gitleaks.toml", "--report-format", "json", "--report-path", "/dev/stdout", "--exit-code", "0")
    try:
        leaks = json.loads(p.stdout[p.stdout.index("["):p.stdout.rindex("]") + 1]) if "[" in p.stdout else []
    except ValueError:
        return [Result("<proyecto>", "gitleaks", FAIL, _tail(p.stdout + p.stderr))]
    if leaks:
        return [Result(x.get("File", "?").replace("/work/", ""), "gitleaks", FAIL, f'{x.get("RuleID")}@{x.get("StartLine")}') for x in leaks]
    return [Result("<proyecto>", "gitleaks", PASS, "sin secretos fuera de la lista permitida (.gitleaks.toml)")]


def step_mypy(ctx) -> list[Result]:
    p = tool("python", "mypy", "--no-error-summary", "--cache-dir=/tmp/mypy")
    n = len([ln for ln in p.stdout.splitlines() if ": error:" in ln])
    if n == 0:
        return [Result("<proyecto>", "mypy", PASS, "services/common/minsa_dist sin errores de tipos")]
    status = FAIL if MYPY_BLOCKING else WARN
    return [Result("<proyecto>", "mypy", status, f"{n} errores de tipos (informativo hasta cerrar la fase 2)" if not MYPY_BLOCKING else f"{n} errores de tipos")]


MYPY_BLOCKING = True       # bloqueante: services/common/minsa_dist quedo sin errores de tipos al cerrar la fase 2


def step_pytest(ctx) -> list[Result]:
    p = tool("python", "python", "-m", "pytest", "tests/unit", "-q", "-p", "no:cacheprovider", "--no-header")
    ok = p.returncode == 0
    return [Result("<proyecto>", "pytest", PASS if ok else FAIL, _tail(p.stdout))]


def step_node_test(ctx) -> list[Result]:
    cmd = "cp -r /work/services/realtime-gateway /tmp/gw && cd /tmp/gw && npm ci --no-audit --no-fund --loglevel=error && npm test"
    p = tool("node", "sh", "-c", cmd, timeout=900)
    return [Result("services/realtime-gateway", "node-test", PASS if p.returncode == 0 else FAIL, _tail(p.stdout + p.stderr))]


def step_terraform(ctx) -> list[Result]:
    out: list[Result] = []
    # fmt por archivo (en una copia: el repo esta montado de solo lectura)
    fmt = tool("terraform", "sh", "-c", "cp -r /work/terraform /tmp/tf && cd /tmp/tf && terraform fmt -check -recursive -list=true 2>&1; true")
    sucios = {ln.strip() for ln in fmt.stdout.splitlines() if ln.strip().endswith(".tf")}
    for f in (x for x in ctx.files if x.endswith(".tf")):
        rel = f[len("terraform/"):] if f.startswith("terraform/") else f
        out.append(Result(f, "terraform-fmt", FAIL if rel in sucios else PASS, "requiere `terraform fmt`" if rel in sucios else ""))
    for d in ("terraform", "terraform/bootstrap"):
        cmd = (f"rm -rf /tmp/tfv && mkdir /tmp/tfv && cp -r /work/{d}/. /tmp/tfv && cd /tmp/tfv && rm -rf .terraform "
               "&& terraform init -backend=false -input=false -no-color >/dev/null 2>&1 && terraform validate -no-color")
        v = tool("terraform", "sh", "-c", cmd, timeout=900)
        out.append(Result(d, "terraform-validate", PASS if v.returncode == 0 else FAIL, _tail(v.stdout + v.stderr)))
    return out


def step_compose(ctx) -> list[Result]:
    out: list[Result] = []
    env = {"AIRFLOW_SECRET_KEY": "x", "AIRFLOW_ADMIN_PASSWORD": "test"}      # compose.yaml la exige (${VAR:?})
    for f, extra in (("compose.private-cloud.yaml", ["--profile", "auth", "--profile", "bi", "--profile", "airflow"]),
                     ("compose.yaml", [])):
        p = subprocess.run(["docker", "compose", "-f", f, *extra, "config", "--quiet"], cwd=ROOT, capture_output=True,
                           text=True, env={**_env(), **env}, encoding="utf-8", errors="replace")
        out.append(Result(f, "compose-config", PASS if p.returncode == 0 else FAIL, _tail(p.stderr)))
    return out


def step_k8s(ctx) -> list[Result]:
    out: list[Result] = []
    k = tool("k8s", "kubectl", "kustomize", "k8s/overlays/dev")
    out.append(Result("k8s/overlays/dev", "kustomize", PASS if k.returncode == 0 else FAIL, _tail(k.stderr)))
    ym = [f for f in ctx.files if f.startswith("k8s/") and f.endswith((".yaml", ".yml")) and not f.endswith("kustomization.yaml")]
    for f in ym:
        p = tool("kubeconform", "/kubeconform", "-strict", "-ignore-missing-schemas", "-summary", f)
        out.append(Result(f, "kubeconform", PASS if p.returncode == 0 else FAIL, _tail(p.stdout + p.stderr)))
    return out


def step_nginx(ctx) -> list[Result]:
    out: list[Result] = []
    for f in (x for x in ctx.files if x.startswith("nginx/") and x.endswith(".conf")):
        # El .conf es un fragmento de conf.d: se envuelve en un nginx.conf minimo y, si pide TLS, se crea un certificado efimero
        cmd = ("apk add --no-cache openssl >/dev/null 2>&1; mkdir -p /etc/ssl/certs /etc/ssl/private; "
               "openssl req -x509 -nodes -newkey rsa:2048 -days 1 -subj /CN=test -keyout /etc/ssl/private/airflow.key "
               "-out /etc/ssl/certs/airflow.crt >/dev/null 2>&1; "
               f"printf 'events {{}}\\nhttp {{\\n include /work/{f};\\n}}\\n' > /tmp/nginx.conf && nginx -t -c /tmp/nginx.conf")
        p = tool("nginx", "sh", "-c", cmd)
        out.append(Result(f, "nginx-t", PASS if p.returncode == 0 else FAIL, _tail(p.stderr)))
    return out


def step_coverage(ctx) -> list[Result]:
    cub, huecos = coverage(ctx.files)
    if huecos:
        return [Result(h, "cobertura", FAIL, "sin validador ni excepcion documentada (ver FILE_RULES/ALLOWLIST)") for h in huecos]
    return [Result("<proyecto>", "cobertura", PASS, f"{len(cub)} archivos cubiertos por un validador o una excepcion documentada")]


def step_builds(ctx) -> list[Result]:
    out: list[Result] = []
    for name, cmd in (("minsa-python", ["docker", "build", "-q", "-f", "services/python.Dockerfile", "-t", "minsa-python:audit", "."]),
                      ("minsa-realtime", ["docker", "build", "-q", "-t", "minsa-realtime:audit", "services/realtime-gateway"]),
                      ("airflow (Dockerfile raiz)", ["docker", "build", "-q", "-t", "minsa-airflow:audit", "."])):
        t0 = time.time()
        p = run(cmd, timeout=3600)
        out.append(Result(name, "docker-build", PASS if p.returncode == 0 else FAIL,
                          f"{time.time() - t0:.0f}s" if p.returncode == 0 else _tail(p.stderr)))
    return out



def step_actionlint(ctx) -> list[Result]:
    wf = [f for f in ctx.files if f.startswith(".github/workflows/") and f.endswith(".yml")]
    out: list[Result] = []
    for f in wf:
        p = tool("actionlint", "actionlint", "-no-color", "-", stdin=_lf(f))
        out.append(Result(f, "actionlint", PASS if p.returncode == 0 else FAIL, _tail(p.stdout + p.stderr)))
    return out


def step_mobile(ctx) -> list[Result]:
    """App movil: `yarn install --frozen-lockfile` (el lock debe estar al dia) y `tsc --noEmit` (tipos)."""
    cmd = ("cp -r /work/mobile /tmp/m && cd /tmp/m && rm -rf node_modules; "
           "yarn install --frozen-lockfile --ignore-scripts --non-interactive >/tmp/y.log 2>&1 || { tail -4 /tmp/y.log; exit 11; }; "
           "./node_modules/.bin/tsc --noEmit")
    p = tool("node-mobile", "sh", "-c", cmd, timeout=1500)
    ok = p.returncode == 0
    detalle = "" if ok else _tail(p.stdout + p.stderr, 8)
    estado_lock = PASS if p.returncode != 11 else FAIL
    out = [Result("mobile/yarn.lock", "yarn-frozen", estado_lock, "" if estado_lock == PASS else detalle)]
    out += [Result(f, "tsc", PASS if ok else FAIL, detalle) for f in ctx.files if f.startswith("mobile/") and f.endswith((".ts", ".tsx"))]
    return out


AUDIT_PROJECT = "minsa-audit"      # unico proyecto Compose sobre el que este orquestador puede hacer `down -v`


def step_integration(ctx) -> list[Result]:
    """Pruebas contra PostgreSQL y Redis REALES en un proyecto Compose AISLADO (`minsa-audit`).

    Volumenes propios (minsa-audit_*), sin puertos publicados al host (tests/compose.audit.yaml): no toca tu
    stack ni tus datos. `down -v` solo se ejecuta sobre ESE proyecto.
    """
    assert AUDIT_PROJECT == "minsa-audit"
    compose = ["docker", "compose", "-p", AUDIT_PROJECT, "-f", "compose.private-cloud.yaml", "-f", "tests/compose.audit.yaml"]
    run([*compose, "down", "-v", "--remove-orphans"], timeout=300)           # arranque limpio, solo de este proyecto
    up = run([*compose, "up", "-d", "--wait", "postgres-catalog", "postgres-dw", "redis"], timeout=900)
    if up.returncode != 0:
        run([*compose, "down", "-v", "--remove-orphans"], timeout=300)
        return [Result("<proyecto>", "integration-up", FAIL, _tail(up.stderr, 8))]
    try:
        cmd = ["docker", "run", "--rm", "--network", f"{AUDIT_PROJECT}_default", "-v", f"{ROOT}:/work:ro",
               "-e", "MINSA_AUDIT_ISOLATED=1", "-e", "REPO_ROOT=/work", "-e", "PYTHONPATH=/work/services/common",
               "-w", "/work", "minsa-tools-python:dev", "python", "-m", "pytest", "tests/integration/db",
               "-q", "-p", "no:cacheprovider", "--no-header", "-rs"]
        p = run(cmd, timeout=1800)
        return [Result("tests/integration/db", "pytest-db", PASS if p.returncode == 0 else FAIL,
                       _tail(p.stdout + p.stderr, 14))]
    finally:
        run([*compose, "down", "-v", "--remove-orphans"], timeout=300)


def step_dags(ctx) -> list[Result]:
    """Carga los DAG con DagBag dentro de la imagen de Airflow (la del Dockerfile raiz): detecta los
    ImportError que, sin esto, solo se descubririan en el EC2 de produccion."""
    script = ("import sys\n"
              "from airflow.models import DagBag\n"
              "bag = DagBag(dag_folder='/work/dags', include_examples=False)\n"
              "for f, e in bag.import_errors.items():\n"
              "    print('IMPORT_ERROR', f, (e.strip().splitlines() or [''])[-1])\n"
              "print('DAGS', ','.join(sorted(bag.dag_ids)))\n"
              "sys.exit(1 if bag.import_errors or not bag.dag_ids else 0)\n")
    env = ["-e", "PYTHONPATH=/work:/work/src", "-e", "S3_BUCKET=bucket-de-prueba", "-e", "AWS_DEFAULT_REGION=us-east-1",
           "-e", "AIRFLOW_HOME=/tmp/airflow", "-e", "AIRFLOW__CORE__LOAD_EXAMPLES=False",
           # Como en produccion, Airflow pone la carpeta de DAG en sys.path (`from ml_config import ...`). Sin esto el
           # resultado dependia del orden de carga: otro DAG hace sys.path.insert y "arreglaba" a los que cargan despues.
           "-e", "AIRFLOW__CORE__DAGS_FOLDER=/work/dags", "-e", "PYTHONDONTWRITEBYTECODE=1"]
    p = tool("airflow", "python", "-c", script, extra=env, timeout=900)
    detalle = _tail(p.stdout, 8) or _tail(p.stderr, 8)
    return [Result("dags/", "dagbag", PASS if p.returncode == 0 else FAIL, detalle)]


def step_selftest(ctx) -> list[Result]:
    """Siembra defectos CONOCIDOS y comprueba que cada puerta los detecta.

    Un validador que nunca falla no demuestra nada. Cada caso es PASS solo si la herramienta
    RECHAZA la entrada defectuosa (codigo de salida distinto de cero).
    """
    token = "ghp_" + "aB3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3zA5"          # formato real de GitHub PAT; no es un secreto
    cmd_nginx = r"printf 'events {}\nhttp { server { listen 80 } }\n' > /tmp/n.conf && nginx -t -c /tmp/n.conf"
    cmd_tf = (r"mkdir /tmp/t && printf 'resource \"aws_instance\" \"x\" {\n  ami = \n}\n' > /tmp/t/main.tf && cd /tmp/t "
              "&& terraform init -backend=false -input=false >/dev/null 2>&1; terraform validate")
    cmd_gl = (f"mkdir /tmp/g && printf 'T=\"{token}\"\\n' > /tmp/g/a.py "
              "&& gitleaks detect --no-git --source /tmp/g --no-banner --exit-code 1")
    casos = [
        ("shellcheck detecta `cd` sin control de error", "shellcheck",
         lambda: tool("shellcheck", "shellcheck", "--severity=warning", "-", stdin="#!/usr/bin/env bash\ncd /no/existe\nrm -rf *\n")),
        ("hadolint detecta WORKDIR relativo (DL3000)", "hadolint",
         lambda: tool("hadolint", "hadolint", "--failure-threshold", "error", "-", stdin="FROM python:3.11\nWORKDIR relativo\n")),
        ("ruff detecta `except:` desnudo (E722)", "ruff",
         lambda: tool("python", "ruff", "check", "--no-cache", "--stdin-filename", "x.py", "-", stdin="try:\n    x = 1\nexcept:\n    pass\n")),
        ("ruff detecta cierre en bucle (B023)", "ruff",
         lambda: tool("python", "ruff", "check", "--no-cache", "--stdin-filename", "x.py", "-",
                      stdin="fs = []\nfor i in range(3):\n    fs.append(lambda: i)\n")),
        ("kubeconform detecta un manifiesto invalido", "kubeconform",
         lambda: tool("kubeconform", "/kubeconform", "-strict", "-",
                      stdin="apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: x\nspec:\n  replicas: tres\n")),
        ("nginx -t detecta un punto y coma ausente", "nginx-t",
         lambda: tool("nginx", "sh", "-c", cmd_nginx)),
        ("terraform validate detecta HCL invalido", "terraform",
         lambda: tool("terraform", "sh", "-c", cmd_tf)),
        ("gitleaks detecta un token con formato real", "gitleaks",
         lambda: tool("gitleaks", "sh", "-c", cmd_gl)),
        ("actionlint detecta un workflow invalido", "actionlint",
         lambda: tool("actionlint", "actionlint", "-no-color", "-",
                      stdin="on: push\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/checkout@v4\n        run: echo hola\n")),
        ("el parser YAML detecta un documento invalido", "yaml",
         lambda: tool("python", "python", "-c", "import yaml; yaml.safe_load('a: [1, 2')")),
    ]
    out: list[Result] = []
    for nombre, validador, fn in casos:
        p = fn()
        detecto = p.returncode != 0
        out.append(Result(nombre, validador, PASS if detecto else FAIL,
                          "defecto detectado" if detecto else "EL VALIDADOR NO DETECTO EL DEFECTO SEMBRADO"))
    return out


# ── Niveles ───────────────────────────────────────────────────────────────────
FAST =[("eol", step_eol), ("digests", step_digests), ("syntax", step_syntax), ("ruff", step_ruff),
        ("node-check", step_node_check), ("gitleaks", step_gitleaks), ("cobertura", step_coverage)]
PR = FAST + [("shellcheck", step_shellcheck), ("hadolint", step_hadolint), ("mypy", step_mypy), ("pytest", step_pytest),
             ("node-test", step_node_test), ("terraform", step_terraform), ("compose", step_compose),
             ("k8s", step_k8s), ("nginx", step_nginx), ("actionlint", step_actionlint), ("dags", step_dags), ("mobile", step_mobile)]
LEVELS = {"fast": FAST, "pr": PR, "selftest": [("selftest", step_selftest)], "dags": [("dags", step_dags)], "builds": [("builds", step_builds)], "integration": [("integration", step_integration)]}


@dataclass
class Ctx:
    files: list[str]
    skip_builds: bool = False


def render_report(level: str, results: list[Result], files: list[str]) -> str:
    por_archivo: dict[str, list[Result]] = {}
    proyecto: list[Result] = []
    conocidos = set(files)
    for r in results:
        if r.scope in conocidos:
            por_archivo.setdefault(r.scope, []).append(r)
        else:
            proyecto.append(r)
    icon = {PASS: "PASS", FAIL: "**FAIL**", WARN: "WARN", SKIP: "SKIP"}
    lines = [f"# Informe de validacion (nivel `{level}`)", "",
             "> GENERADO por `scripts/validate.py`. No editar a mano.", "",
             f"Archivos considerados: {len(files)}. Fecha: {time.strftime('%Y-%m-%d %H:%M:%S')}", "",
             "## Pasos de proyecto", "", "| Validador | Alcance | Resultado | Detalle |", "|---|---|---|---|"]
    for r in proyecto:
        lines.append(f"| {r.validator} | {r.scope} | {icon[r.status]} | {r.detail.replace('|', '/')} |")
    lines += ["", "## Por archivo", "", "| Archivo | Validador | Resultado | Detalle |", "|---|---|---|---|"]
    for f in files:
        rs = por_archivo.get(f, [])
        if rs:
            for r in rs:
                lines.append(f"| `{f}` | {r.validator} | {icon[r.status]} | {r.detail.replace('|', '/')} |")
        else:
            razon = allowlist_reason(f)
            lines.append(f"| `{f}` | {', '.join(validators_for(f)) or '—'} | SKIP | {razon or 'validador de otro nivel'} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("level", choices=list(LEVELS), help="nivel de validacion")
    ap.add_argument("--report", help="escribe un informe Markdown por archivo en esta ruta")
    ap.add_argument("--skip-builds", action="store_true", help="no construye las imagenes Docker (nivel pr)")
    args = ap.parse_args(argv)

    files = tracked_files()
    ctx = Ctx(files=files, skip_builds=args.skip_builds)
    steps = list(LEVELS[args.level])
    if args.level == "pr" and not args.skip_builds:
        steps.append(("builds", step_builds))

    results: list[Result] = []
    resumen: list[tuple[str, str, float]] = []
    for name, fn in steps:
        t0 = time.time()
        try:
            rs = fn(ctx)
        except subprocess.TimeoutExpired:
            rs = [Result("<proyecto>", name, FAIL, "tiempo de espera agotado")]
        except Exception as exc:  # noqa: BLE001 -- un paso roto no debe ocultar el resultado de los demas
            rs = [Result("<proyecto>", name, FAIL, f"{type(exc).__name__}: {exc}")]
        results.extend(rs)
        estado = FAIL if any(r.status == FAIL for r in rs) else WARN if any(r.status == WARN for r in rs) else PASS
        resumen.append((name, estado, time.time() - t0))
        print(f"[{estado:4s}] {name:12s} {time.time() - t0:6.1f}s  ({len(rs)} resultados)", flush=True)
        for r in rs:
            if r.status == FAIL:
                print(f"         FALLA {r.scope} [{r.validator}] {r.detail}", flush=True)

    if args.report:
        (ROOT / args.report).write_text(render_report(args.level, results, files), encoding="utf-8", newline="\n")
        print(f"informe escrito en {args.report}")
    fallos = sum(1 for r in results if r.status == FAIL)
    print(f"\nNivel {args.level}: {len(results)} resultados, {fallos} fallo(s), {sum(1 for r in results if r.status == WARN)} aviso(s)")
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main())
