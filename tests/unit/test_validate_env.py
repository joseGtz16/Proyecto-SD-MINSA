"""scripts/validate_env.py: detecta valores de demostracion en un despliegue publico."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import validate_env  # noqa: E402

DEFAULTS = validate_env.defaults_del_compose()


def test_los_defaults_salen_del_compose_real():
    assert DEFAULTS["PG_PASSWORD"] == "minsa" and DEFAULTS["RABBITMQ_PASSWORD"] == "minsa"
    assert "KEYCLOAK_ADMIN_PASSWORD" in DEFAULTS


def _seguro() -> dict[str, str]:
    return {"PG_PASSWORD": "p9!x", "RABBITMQ_PASSWORD": "r8!y", "KEYCLOAK_ADMIN_PASSWORD": "k7!z",
            "AIRFLOW_OIDC_CLIENT_SECRET": "s6!w", "AUTH_ENABLED": "true", "ENABLE_FAULT_INJECTION": "false"}


def test_entorno_seguro_no_tiene_problemas():
    assert validate_env.revisar(_seguro(), DEFAULTS) == []


def test_contrasena_con_valor_de_demo_es_un_problema():
    env = _seguro() | {"PG_PASSWORD": "minsa"}
    assert ("PG_PASSWORD", "igual al valor de demostracion 'minsa'") in validate_env.revisar(env, DEFAULTS)


def test_contrasena_sin_definir_es_un_problema():
    env = {k: v for k, v in _seguro().items() if k != "RABBITMQ_PASSWORD"}
    assert any(var == "RABBITMQ_PASSWORD" and "sin definir" in msg for var, msg in validate_env.revisar(env, DEFAULTS))


def test_en_publico_la_autenticacion_es_obligatoria():
    env = _seguro() | {"AUTH_ENABLED": "false"}
    assert any(var == "AUTH_ENABLED" for var, _ in validate_env.revisar(env, DEFAULTS))


def test_en_publico_no_se_permite_la_inyeccion_de_fallos():
    env = _seguro() | {"ENABLE_FAULT_INJECTION": "true"}
    assert any(var == "ENABLE_FAULT_INJECTION" for var, _ in validate_env.revisar(env, DEFAULTS))


def test_el_modo_publico_falla_y_el_normal_solo_avisa(tmp_path, capsys):
    env_file = tmp_path / "x.env"
    env_file.write_text("PG_PASSWORD=minsa\n", encoding="utf-8")
    assert validate_env.main(["--env-file", str(env_file), "--public"]) == 1
    assert validate_env.main(["--env-file", str(env_file)]) == 0
    assert "PG_PASSWORD" in capsys.readouterr().out
