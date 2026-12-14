from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Any

import jwt
from fastapi import Depends, Header

from app.config import Settings, get_settings
from app.errors import ApiError
from app.roles import ROLES


@dataclass(frozen=True)
class Principal:
    user_id: str
    role: str
    tenant_id: str


@lru_cache
def _jwks_client(url: str) -> jwt.PyJWKClient:
    # Keys are cached for an hour and refetched when a token names an unknown key id.
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=3600)


def _signing_key(token: str, settings: Settings) -> Any:
    if settings.auth_public_key:
        return settings.auth_public_key
    if settings.auth_jwks_url:
        try:
            return _jwks_client(settings.auth_jwks_url).get_signing_key_from_jwt(token).key
        except jwt.PyJWKClientConnectionError as exc:
            raise ApiError(
                503, "AUTH_UNAVAILABLE", "Token keys cannot be fetched right now."
            ) from exc
    raise ApiError(503, "AUTH_UNAVAILABLE", "No token key is configured.")


def verify_token(token: str, settings: Settings) -> Principal:
    key = _signing_key(token, settings)
    try:
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            leeway=settings.jwt_leeway_seconds,
            options={"require": ["exp", "iat", "sub"]},
        )
    except jwt.PyJWTError as exc:
        raise ApiError(401, "UNAUTHORIZED", "A valid access token is required.") from exc
    role, tenant = claims.get("role"), claims.get("tenant_id")
    if not isinstance(role, str) or not role or not isinstance(tenant, str) or not tenant:
        raise ApiError(401, "UNAUTHORIZED", "The token lacks the role or tenant_id claim.")
    return Principal(user_id=str(claims["sub"]), role=role, tenant_id=tenant)


def get_principal(
    settings: Annotated[Settings, Depends(get_settings)],
    authorization: Annotated[str | None, Header()] = None,
) -> Principal:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise ApiError(401, "UNAUTHORIZED", "A valid access token is required.")
    principal = verify_token(token.strip(), settings)
    if principal.role not in ROLES:
        # Signed by the gateway but outside ADR-0001 (#197): never guess its rights.
        raise ApiError(403, "FORBIDDEN", f"The role {principal.role!r} is not a DWMS role.")
    if principal.role not in settings.allowed_roles:
        raise ApiError(403, "FORBIDDEN", f"The role {principal.role!r} cannot read analytics.")
    return principal
