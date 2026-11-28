"""Seguridad basada en OpenID Connect / JWT (laboratorio "Seguridad basada en OKTA").

El servicio NO conoce al proveedor de identidad: valida la firma del token con las
claves públicas publicadas en el JWKS del emisor (OIDC discovery). Por eso el mismo
código acepta tokens de Keycloak (nube privada) o de un tenant de Okta (nube
pública) cambiando solo OIDC_ISSUER/OIDC_AUDIENCE.

    AUTH_ENABLED=true
    OIDC_ISSUER=http://keycloak:8080/realms/minsa      | https://<tenant>.okta.com/oauth2/default
    OIDC_AUDIENCE=minsa-api                             | api://default
    OIDC_ROLES_CLAIM=realm_access.roles                 | groups

Autenticación (401: ¿quién eres?) y autorización por roles (403: ¿puedes hacerlo?) son
pasos distintos: `require_role` aplica RBAC sobre el claim de roles del token.
"""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Any, Dict, List, Optional

import jwt
import requests


class AuthError(Exception):
    pass


class Forbidden(Exception):
    pass


def enabled() -> bool:
    return os.getenv("AUTH_ENABLED", "false").lower() in ("1", "true", "yes")


@lru_cache(maxsize=1)
def _jwks_client() -> "jwt.PyJWKClient":
    issuer = os.environ["OIDC_ISSUER"].rstrip("/")
    internal = os.getenv("OIDC_INTERNAL_ISSUER", issuer).rstrip("/")   # URL alcanzable desde el contenedor
    conf = requests.get(f"{internal}/.well-known/openid-configuration", timeout=5).json()
    jwks_uri = conf["jwks_uri"].replace(issuer, internal)
    return jwt.PyJWKClient(jwks_uri, cache_keys=True)


def verify(authorization: Optional[str]) -> Dict[str, Any]:
    """Valida 'Bearer <jwt>' (firma RS256, emisor, audiencia, expiración)."""
    if not enabled():
        return {"sub": "anonymous", "auth": "disabled"}
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AuthError("Falta el header Authorization: Bearer <token>")
    token = authorization.split(" ", 1)[1]
    try:
        key = _jwks_client().get_signing_key_from_jwt(token).key
        return jwt.decode(token, key, algorithms=["RS256"],
                          audience=os.getenv("OIDC_AUDIENCE") or None,
                          issuer=os.environ["OIDC_ISSUER"].rstrip("/"),
                          options={"verify_aud": bool(os.getenv("OIDC_AUDIENCE"))})
    except jwt.PyJWTError as exc:
        raise AuthError(f"Token inválido: {exc}") from exc


def roles(claims: Dict[str, Any]) -> List[str]:
    """Roles del token según OIDC_ROLES_CLAIM (ruta con puntos: realm_access.roles | groups)."""
    value: Any = claims
    for part in os.getenv("OIDC_ROLES_CLAIM", "realm_access.roles").split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return [str(r) for r in value] if isinstance(value, list) else []


def require_role(claims: Dict[str, Any], role: str) -> Dict[str, Any]:
    """RBAC: sin auth activa no se restringe; con auth, el token debe traer el rol."""
    if not enabled():
        return claims
    if role not in roles(claims):
        raise Forbidden(f"Se requiere el rol '{role}'")
    return claims
