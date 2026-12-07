"""Signed caller identity for MCP servers behind the MCP proxy.

The proxy can't hand the caller's own credential upstream: it strips Authorization, and
a plain "X-User" header would be spoofable because the proxy forwards client headers.
Instead it attaches ``X-WAIP-Identity``: a short-lived RS256 JWT the platform signs,
bound to the one MCP entry it is sent to (``aud = "mcp:<entry name>"``). MCP servers
verify it against the public keys at ``/api/auth/jwks.json``.

Claims: ``sub`` and ``preferred_username`` are the caller's Keycloak username (the WAIP
username), plus ``email`` when known. Only identities the platform actually knows are
asserted: a Keycloak session or bearer token, a local access token, or a service token
whose owner was recorded when it was created. Anything else gets no header.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import uuid
from dataclasses import dataclass
from typing import Any, Optional

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from sqlalchemy.orm import Session as DbSession

from app import models
from app.services import auth_service

IDENTITY_HEADER = "X-WAIP-Identity"
# Every client-sent header with this prefix is dropped by the proxy, so callers can't
# smuggle in an identity of their own.
RESERVED_HEADER_PREFIX = "x-waip-"
ASSERTION_TTL_SECONDS = 120
ALGORITHM = "RS256"


def issuer() -> str:
    return os.getenv("WEAVERAI_IDENTITY_ISSUER", "weaverai-platform")


def audience_for(entry_name: str) -> str:
    return f"mcp:{entry_name}"


@dataclass(frozen=True)
class CallerIdentity:
    username: str
    email: Optional[str] = None


def identity_of(principal: Any, request: Any, db: DbSession) -> Optional[CallerIdentity]:
    """Who the authenticated principal really is, or None when the platform can't tell.

    ``principal`` is what the auth middleware stored in ``request.state.user``: a Keycloak
    ``models.Session``, Keycloak bearer-token claims (dict), or a ``models.User`` resolved
    from a local access token or a service token. A service token resolves to a User by
    role (possibly not its creator), so for those the token's recorded owner is used.
    """
    if isinstance(principal, models.Session):
        return _identity(principal.username, principal.email)
    if isinstance(principal, dict):
        return _identity(principal.get("preferred_username"), principal.get("email"))
    if isinstance(principal, models.User):
        token = auth_service.get_token_from_request(request)
        if not token:
            return None
        if token.startswith(auth_service.SERVICE_TOKEN_PREFIX):
            st = (
                db.query(models.ServiceToken)
                .filter(models.ServiceToken.token_hash == auth_service.hash_token(token))
                .first()
            )
            return _identity(st.owner_username, st.owner_email) if st else None
        return _identity(principal.username, principal.email)
    return None


def _identity(username: Optional[str], email: Optional[str]) -> Optional[CallerIdentity]:
    if not isinstance(username, str) or not username.strip():
        return None
    return CallerIdentity(username=username.strip(), email=email or None)


def mint(db: DbSession, identity: CallerIdentity, audience: str) -> str:
    kid, key = _signing_key(db)
    now = dt.datetime.now(dt.timezone.utc)
    claims: dict[str, Any] = {
        "iss": issuer(),
        "aud": audience,
        "sub": identity.username,
        "preferred_username": identity.username,
        "iat": now,
        "nbf": now,
        "exp": now + dt.timedelta(seconds=ASSERTION_TTL_SECONDS),
        "jti": uuid.uuid4().hex,
    }
    if identity.email:
        claims["email"] = identity.email
    return jwt.encode(claims, key, algorithm=ALGORITHM, headers={"kid": kid})


def jwks(db: DbSession) -> dict[str, list[dict[str, Any]]]:
    """Public keys for every signing key (several can exist if workers raced at first use)."""
    keys = []
    for row in db.query(models.SigningKey).all():
        public = serialization.load_pem_private_key(row.private_key_pem.encode(), password=None).public_key()
        jwk = json.loads(RSAAlgorithm.to_jwk(public))
        jwk.update({"kid": row.kid, "alg": ALGORITHM, "use": "sig"})
        keys.append(jwk)
    return {"keys": keys}


_loaded: dict[str, Any] = {}


def _signing_key(db: DbSession) -> tuple[str, Any]:
    """The newest signing key, generated on first use and stored in the platform DB."""
    row = db.query(models.SigningKey).order_by(models.SigningKey.created_at.desc()).first()
    if row is None:
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode()
        row = models.SigningKey(kid=uuid.uuid4().hex, private_key_pem=pem)
        db.add(row)
        db.commit()
    key = _loaded.get(row.kid)
    if key is None:
        key = serialization.load_pem_private_key(row.private_key_pem.encode(), password=None)
        _loaded[row.kid] = key
    return row.kid, key
