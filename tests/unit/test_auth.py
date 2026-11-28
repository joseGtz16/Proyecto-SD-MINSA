import pytest

from minsa_dist import auth

KEYCLOAK = {"sub": "u1", "realm_access": {"roles": ["analista", "default-roles-minsa"]}}
OKTA = {"sub": "u2", "groups": ["operador"]}


def test_roles_claim_keycloak_por_defecto(monkeypatch):
    monkeypatch.delenv("OIDC_ROLES_CLAIM", raising=False)
    assert auth.roles(KEYCLOAK) == ["analista", "default-roles-minsa"]
    assert auth.roles(OKTA) == []


def test_roles_claim_configurable_para_okta(monkeypatch):
    monkeypatch.setenv("OIDC_ROLES_CLAIM", "groups")
    assert auth.roles(OKTA) == ["operador"]
    assert auth.roles({"groups": "no-es-lista"}) == []


def test_require_role_con_auth(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "true")
    monkeypatch.delenv("OIDC_ROLES_CLAIM", raising=False)
    assert auth.require_role(KEYCLOAK, "analista") is KEYCLOAK
    with pytest.raises(auth.Forbidden, match="operador"):
        auth.require_role(KEYCLOAK, "operador")


def test_sin_auth_no_restringe(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "false")
    claims = auth.verify(None)
    assert auth.require_role(claims, "operador") == claims
