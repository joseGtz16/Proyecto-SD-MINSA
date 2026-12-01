"""user_data de la EC2 de Airflow (terraform/modules/compute/main.tf): se renderiza y se comprueba SIN tocar AWS.

Regresion real: el script anterior hacia `apt-get install docker.io docker-compose-plugin nginx certbot ...` con
`set -e`. En Ubuntu 22.04 `docker-compose-plugin` NO existe en los repositorios de Ubuntu (se verifico: sin el
repositorio de Docker no tiene candidato), asi que el script abortaba y Docker nunca se instalaba. Ademas instalaba
un nginx del host que nadie usa y que ocupa el puerto 80 que publica el contenedor nginx de compose.yaml.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

TF = Path(__file__).resolve().parents[2] / "terraform"


def _defaults() -> dict[str, str]:
    """Valores por defecto de las variables de Docker, tal como estan en terraform/variables.tf."""
    texto = (TF / "variables.tf").read_text(encoding="utf-8")
    out = {}
    for nombre in ("docker_ce_version", "containerd_version", "docker_compose_plugin_version"):
        m = re.search(rf'variable "{nombre}" \{{[^}}]*default\s*=\s*"([^"]+)"', texto)
        assert m, f"falta el valor por defecto de {nombre}"
        out[nombre] = m.group(1)
    return out


def _user_data_renderizado() -> str:
    texto = (TF / "modules" / "compute" / "main.tf").read_text(encoding="utf-8")
    m = re.search(r"user_data\s*=\s*<<-USERDATA\n(.*?)\n\s*USERDATA", texto, re.S)
    assert m, "no se encontro el heredoc user_data"
    cuerpo = m.group(1)
    for nombre, valor in _defaults().items():
        cuerpo = cuerpo.replace("${var." + nombre + "}", valor)
    assert "${var." not in cuerpo, "quedaron variables de Terraform sin sustituir"
    return "\n".join(linea[4:] if linea.startswith("    ") else linea for linea in cuerpo.splitlines()) + "\n"


SCRIPT = _user_data_renderizado()


def test_la_sintaxis_de_bash_es_valida():
    p = subprocess.run(["bash", "-n"], input=SCRIPT.encode(), capture_output=True)
    assert p.returncode == 0, p.stderr.decode()


def test_falla_rapido_ante_cualquier_error():
    assert "set -euxo pipefail" in SCRIPT


CODIGO = "\n".join(ln for ln in SCRIPT.splitlines() if not ln.strip().startswith("#"))      # sin comentarios


@pytest.mark.parametrize("prohibido", ["docker.io", "nginx", "certbot"])
def test_no_instala_lo_que_no_existe_o_no_se_usa(prohibido):
    """Se mira el CODIGO, no los comentarios (que explican justamente por que ya no se instalan)."""
    assert prohibido not in CODIGO.replace("download.docker.com", "")


def test_usa_el_repositorio_oficial_con_la_clave_verificada_por_huella():
    assert "https://download.docker.com/linux/ubuntu/gpg" in SCRIPT
    assert "9DC858229FC7DD38854AE2D88D81803C0EBFCD88" in SCRIPT, "huella oficial de la clave de Docker"
    # y el script debe ABORTAR si no coincide
    assert re.search(r'if \[ "\$FPR_REAL" != "\$FPR_ESPERADA" \]; then.*?exit 1', SCRIPT, re.S)


def test_las_versiones_estan_fijadas_y_retenidas():
    versiones = _defaults()
    for paquete, version in (("docker-ce", versiones["docker_ce_version"]),
                             ("docker-ce-cli", versiones["docker_ce_version"]),
                             ("containerd.io", versiones["containerd_version"]),
                             ("docker-compose-plugin", versiones["docker_compose_plugin_version"])):
        assert f"{paquete}={version}" in SCRIPT, f"{paquete} debe instalarse con version fija"
    assert "apt-mark hold docker-ce docker-ce-cli containerd.io docker-compose-plugin" in SCRIPT


def test_las_versiones_son_para_ubuntu_22_04():
    assert all(v.endswith("~ubuntu.22.04~jammy") for v in _defaults().values())


def test_imdsv2_obligatorio_y_disco_cifrado():
    texto = (TF / "modules" / "compute" / "main.tf").read_text(encoding="utf-8")
    assert re.search(r'http_tokens\s*=\s*"required"', texto)
    assert re.search(r"encrypted\s*=\s*true", texto)
