import base64
import datetime as dt
import hashlib
import hmac
import logging
import os
import re
import secrets
import threading
import time
import urllib.parse
from typing import Optional, Tuple

import httpx
import jwt
from jwt import PyJWKClient
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from sqlalchemy.orm import Session

from app import models

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# OIDC / Keycloak configuration
# ---------------------------------------------------------------------------
KEYCLOAK_ISSUER_URL = os.getenv("KEYCLOAK_ISSUER_URL", "").rstrip("/")
# In-cluster URL for token/JWKS HTTP calls (pods cannot resolve public auth hostnames).
KEYCLOAK_INTERNAL_ISSUER_URL = (
    os.getenv("KEYCLOAK_INTERNAL_ISSUER_URL", KEYCLOAK_ISSUER_URL).rstrip("/")
)
KEYCLOAK_CLIENT_ID = os.getenv("KEYCLOAK_CLIENT_ID", "platform")
KEYCLOAK_CLIENT_SECRET = os.getenv("KEYCLOAK_CLIENT_SECRET", "")
OIDC_REDIRECT_URI = os.getenv("OIDC_REDIRECT_URI", "")
SESSION_SECRET_KEY = os.getenv("SESSION_SECRET_KEY", secrets.token_urlsafe(32))
SESSION_TTL_SECONDS = int(os.getenv("SESSION_TTL_SECONDS", str(8 * 3600)))

_jwks_client: Optional[PyJWKClient] = None


def keycloak_enabled() -> bool:
    return bool(KEYCLOAK_ISSUER_URL and KEYCLOAK_CLIENT_SECRET)


def keycloak_admin_users_url() -> Optional[str]:
    """
    Public Keycloak Admin Console URL deep-linked to realm users.

    Uses the master admin console entry (/admin/master/console/) so the bootstrap
    admin user (secret keycloak/admin-password) can sign in. A realm-only login
    path prompts for a realm user, not the global admin account.
    """
    if not keycloak_enabled():
        return None
    issuer = KEYCLOAK_ISSUER_URL.rstrip("/")
    if "/realms/" not in issuer:
        return None
    base, realm_part = issuer.rsplit("/realms/", 1)
    realm = realm_part.split("/")[0]
    if not realm:
        return None
    return f"{base}/admin/master/console/#/{realm}/users"


def local_login_enabled() -> bool:
    """Local username/password login remains available when explicitly enabled (default: true)."""
    if os.getenv("WEAVERAI_LOCAL_LOGIN_ENABLED", "true").strip().lower() in ("0", "false", "no"):
        return False
    return True


def _get_jwks_client() -> PyJWKClient:
    global _jwks_client
    if _jwks_client is None:
        _jwks_client = PyJWKClient(
            f"{KEYCLOAK_INTERNAL_ISSUER_URL}/protocol/openid-connect/certs",
            cache_keys=True,
            lifespan=300,
        )
    return _jwks_client


def generate_pkce_pair() -> Tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return verifier, challenge


def generate_state() -> str:
    return secrets.token_urlsafe(32)


def sign_state(state: str) -> str:
    sig = hmac.new(SESSION_SECRET_KEY.encode(), state.encode(), hashlib.sha256).hexdigest()
    return f"{state}.{sig}"


def verify_state(signed_state: str, raw_state: str) -> bool:
    expected = sign_state(raw_state)
    return hmac.compare_digest(expected, signed_state)


def _issuer_variants(url: str) -> set[str]:
    """Accept http/https variants of the same issuer URL (common installer mismatch)."""
    normalized = (url or "").strip().rstrip("/")
    if not normalized:
        return set()
    variants = {normalized}
    if normalized.startswith("https://"):
        variants.add("http://" + normalized[len("https://") :])
    elif normalized.startswith("http://"):
        variants.add("https://" + normalized[len("http://") :])
    return variants


def _keycloak_trusted_issuers() -> set[str]:
    """Issuers we accept in access tokens (public + in-cluster backchannel)."""
    issuers: set[str] = set()
    for raw in (KEYCLOAK_ISSUER_URL, KEYCLOAK_INTERNAL_ISSUER_URL):
        issuers |= _issuer_variants(raw or "")
    return issuers


def validate_keycloak_token(token: str) -> dict:
    """Validate Keycloak access tokens.

    Keycloak often sets aud to 'account' (not the OIDC client id). The client that
    obtained the token is in azp; accept when azp matches or aud includes our client.

    Token exchange from the backend uses the in-cluster Keycloak URL, so the iss claim
    may match KEYCLOAK_INTERNAL_ISSUER_URL even when users sign in via the public URL.
    """
    trusted_issuers = _keycloak_trusted_issuers()
    if not trusted_issuers:
        raise jwt.InvalidIssuerError("KEYCLOAK_ISSUER_URL is not configured")

    client = _get_jwks_client()
    signing_key = client.get_signing_key_from_jwt(token)
    claims = jwt.decode(
        token,
        signing_key.key,
        algorithms=["RS256"],
        options={"verify_exp": True, "verify_aud": False, "verify_iss": False},
    )
    token_issuer = (claims.get("iss") or "").rstrip("/")
    if token_issuer not in trusted_issuers:
        raise jwt.InvalidIssuerError(
            f"Invalid issuer: {token_issuer!r} (expected one of {sorted(trusted_issuers)!r})"
        )
    azp = claims.get("azp") or claims.get("client_id")
    aud = claims.get("aud")
    if isinstance(aud, str):
        audiences = {aud}
    elif isinstance(aud, list):
        audiences = set(aud)
    else:
        audiences = set()
    if azp != KEYCLOAK_CLIENT_ID and KEYCLOAK_CLIENT_ID not in audiences:
        raise jwt.InvalidAudienceError(
            f"Token not issued for client {KEYCLOAK_CLIENT_ID!r} (azp={azp!r}, aud={aud!r})"
        )
    return claims


def extract_role_from_claims(claims: dict) -> Optional[str]:
    """Platform role from ``resource_access[KEYCLOAK_CLIENT_ID].roles``.

    Precedence: admin > viewer.
    """
    roles = (
        claims.get("resource_access", {})
        .get(KEYCLOAK_CLIENT_ID, {})
        .get("roles", [])
    )
    if "admin" in roles:
        return "admin"
    if "viewer" in roles:
        return "viewer"
    return None


def exchange_code_for_tokens(code: str, code_verifier: str) -> dict:
    resp = httpx.post(
        f"{KEYCLOAK_INTERNAL_ISSUER_URL}/protocol/openid-connect/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": OIDC_REDIRECT_URI,
            "client_id": KEYCLOAK_CLIENT_ID,
            "client_secret": KEYCLOAK_CLIENT_SECRET,
            "code_verifier": code_verifier,
        },
        verify=False,
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()


def _public_issuer_headers() -> dict:
    """Forwarded headers that make Keycloak answer an in-cluster call as its public host.

    Keycloak derives the issuer from the request, and a refresh token is only valid for the
    issuer it was minted under (the public auth hostname). Without these, a call to the
    internal URL expects the internal issuer and rejects every refresh as invalid_grant.
    """
    if not KEYCLOAK_ISSUER_URL or KEYCLOAK_INTERNAL_ISSUER_URL == KEYCLOAK_ISSUER_URL:
        return {}
    public = urllib.parse.urlparse(KEYCLOAK_ISSUER_URL)
    return {"X-Forwarded-Host": public.netloc, "X-Forwarded-Proto": public.scheme}


def refresh_keycloak_token(refresh_token: str) -> dict:
    resp = httpx.post(
        f"{KEYCLOAK_INTERNAL_ISSUER_URL}/protocol/openid-connect/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": KEYCLOAK_CLIENT_ID,
            "client_secret": KEYCLOAK_CLIENT_SECRET,
        },
        headers=_public_issuer_headers(),
        verify=False,
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()


def build_keycloak_logout_url(
    id_token_hint: Optional[str] = None,
    post_logout_redirect: Optional[str] = None,
    client_id: Optional[str] = None,
) -> str:
    """RP-initiated logout URL. Without a valid id_token_hint Keycloak stops on a
    "Do you want to log out?" confirmation page, so callers should pass one."""
    import urllib.parse

    url = f"{KEYCLOAK_ISSUER_URL}/protocol/openid-connect/logout"
    params = []
    if id_token_hint:
        params.append(f"id_token_hint={urllib.parse.quote(id_token_hint, safe='')}")
    if post_logout_redirect:
        params.append(f"post_logout_redirect_uri={urllib.parse.quote(post_logout_redirect, safe='')}")
    if client_id and post_logout_redirect:
        params.append(f"client_id={urllib.parse.quote(client_id, safe='')}")
    return f"{url}?{'&'.join(params)}" if params else url


def _utcnow_session() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def purge_expired_sessions(db: Session) -> int:
    """Delete sessions past expires_at, plus their in-memory refresh state; returns the count.

    get_session only removes a session when its own cookie is presented, so abandoned ones
    (and the Keycloak tokens they hold) would otherwise stay in the table forever.
    """
    now = _utcnow_session()
    expired = db.query(models.Session.id).filter(models.Session.expires_at <= now)
    ids = [sid for (sid,) in expired.all()]
    if not ids:
        return 0
    db.query(models.Session).filter(models.Session.expires_at <= now).delete(synchronize_session=False)
    db.commit()
    with _refresh_locks_guard:
        for sid in ids:
            _refresh_locks.pop(sid, None)
            _refresh_backoff_until.pop(sid, None)
    return len(ids)


def create_session(
    db: Session,
    *,
    user_sub: str,
    username: str,
    email: Optional[str],
    role: str,
    access_token: str,
    refresh_token: Optional[str],
    access_token_expires_at: dt.datetime,
    email_verified: bool = False,
    ttl_seconds: Optional[int] = None,
) -> str:
    try:
        purge_expired_sessions(db)
    except Exception:
        db.rollback()
        logger.warning("Failed to purge expired sessions", exc_info=True)
    session_id = secrets.token_urlsafe(48)
    expires_at = _utcnow_session() + dt.timedelta(seconds=ttl_seconds or SESSION_TTL_SECONDS)
    db.add(
        models.Session(
            id=session_id,
            user_sub=user_sub,
            username=username,
            email=email,
            email_verified=bool(email_verified),
            role=role,
            access_token=access_token,
            refresh_token=refresh_token,
            access_token_expires_at=access_token_expires_at,
            expires_at=expires_at,
        )
    )
    db.commit()
    return session_id


def get_session(db: Session, session_id: str):
    now = _utcnow_session()
    session = db.query(models.Session).filter(models.Session.id == session_id).first()
    if not session:
        return None
    expires = session.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=dt.timezone.utc)
    if expires <= now:
        db.delete(session)
        db.commit()
        return None
    return session


REFRESH_BACKOFF_SECONDS = 30
# session id -> time.monotonic() before which a failed refresh is not retried, so a broken
# refresh doesn't add a blocking Keycloak round trip to every API request.
_refresh_backoff_until: dict[str, float] = {}
# Per-session lock so parallel requests don't all refresh with the same refresh token
# (Keycloak may rotate it, which would make the losers fail with invalid_grant).
_refresh_locks: dict[str, threading.Lock] = {}
_refresh_locks_guard = threading.Lock()


def _refresh_lock(session_id: str) -> threading.Lock:
    with _refresh_locks_guard:
        return _refresh_locks.setdefault(session_id, threading.Lock())


def _access_token_expiring(session) -> bool:
    expires = session.access_token_expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=dt.timezone.utc)
    return (expires - _utcnow_session()).total_seconds() <= 60


def _keycloak_error(exc: Exception) -> str:
    """Keycloak's `error: description` from a failed token call, else str(exc)."""
    if isinstance(exc, httpx.HTTPStatusError):
        try:
            body = exc.response.json()
            return f"{body.get('error')}: {body.get('error_description', '')}".strip()
        except Exception:
            return exc.response.text[:200] or str(exc)
    return str(exc)


# invalid_grant descriptions meaning this user's Keycloak session/refresh token has really
# ended. Anything else (e.g. "Invalid token issuer", bad client config) is systemic, so it
# must not log users out: it is retried after a backoff instead.
_DEAD_SESSION_REASONS = (
    "not active",
    "session not active",
    "stale token",
    "session not found",
    "session doesn't have required client",
)


def _session_is_dead(exc: Exception, reason: str) -> bool:
    if not isinstance(exc, httpx.HTTPStatusError) or not reason.startswith("invalid_grant"):
        return False
    return any(marker in reason.lower() for marker in _DEAD_SESSION_REASONS)


def refresh_session_if_needed(db: Session, session) -> bool:
    """Refresh the Keycloak access token when close to expiry.

    Returns False when the session was dropped because Keycloak rejected its refresh token
    (invalid_grant: SSO session expired/revoked) — callers must then treat the request as
    unauthenticated so the user is sent through a clean re-login. True otherwise, including
    transient failures (the session keeps working; the refresh is retried after a backoff).
    """
    if not session.refresh_token:
        return True
    if not _access_token_expiring(session):
        return True
    sid = session.id
    if time.monotonic() < _refresh_backoff_until.get(sid, 0.0):
        return True
    with _refresh_lock(sid):
        # Another request may have refreshed while we waited for the lock.
        db.refresh(session)
        if not _access_token_expiring(session):
            return True
        try:
            tokens = refresh_keycloak_token(session.refresh_token)
            session.access_token = tokens["access_token"]
            session.refresh_token = tokens.get("refresh_token", session.refresh_token)
            session.access_token_expires_at = _utcnow_session() + dt.timedelta(
                seconds=tokens.get("expires_in", 300)
            )
            db.commit()
            _refresh_backoff_until.pop(sid, None)
            return True
        except Exception as exc:
            reason = _keycloak_error(exc)
            logger.warning("Failed to refresh Keycloak token for session %s: %s", sid, reason)
            if _session_is_dead(exc, reason):
                # A concurrent refresh may have rotated the token under us: only drop the
                # session if it still isn't fresh once we re-read it.
                db.refresh(session)
                if not _access_token_expiring(session):
                    return True
                db.delete(session)
                db.commit()
                _refresh_backoff_until.pop(sid, None)
                with _refresh_locks_guard:
                    _refresh_locks.pop(sid, None)
                return False
            _refresh_backoff_until[sid] = time.monotonic() + REFRESH_BACKOFF_SECONDS
            return True


def revoke_session(db: Session, session_id: str) -> None:
    db.query(models.Session).filter(models.Session.id == session_id).delete()
    db.commit()


def get_session_cookie(request) -> Optional[str]:
    return request.cookies.get("waip_session")


def get_actor_label(request) -> Optional[str]:
    """Human-readable identity for attribution fields (e.g. ``updated_by``).

    ``request.state.user`` is set by ``authz_middleware`` and is one of a
    Keycloak-session ``models.Session``, a local/service ``models.User``, or
    raw Keycloak claims (dict) — normalize whichever shape shows up. Absent
    when authz is disabled (e.g. in tests), hence the ``getattr`` default.
    """
    user = getattr(request.state, "user", None)
    if isinstance(user, models.Session):
        return user.username or user.user_sub
    if isinstance(user, models.User):
        return user.username
    if isinstance(user, dict):
        return user.get("preferred_username") or user.get("sub")
    return None


# ---------------------------------------------------------------------------
# Legacy opaque tokens + local users
# ---------------------------------------------------------------------------
ACCESS_TTL_SECONDS = int(os.getenv("WEAVERAI_ACCESS_TTL_SECONDS", "900"))
REFRESH_TTL_SECONDS = int(os.getenv("WEAVERAI_REFRESH_TTL_SECONDS", "86400"))
PBKDF2_ITERATIONS = int(os.getenv("WEAVERAI_PASSWORD_PBKDF2_ITERATIONS", "390000"))


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def normalize_to_utc(value: dt.datetime) -> dt.datetime:
    if value is None:
        return value
    if value.tzinfo is None:
        return value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _derive_password_hash(password: str, salt: bytes, iterations: int) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=iterations,
    )
    return kdf.derive(password.encode("utf-8"))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    key = _derive_password_hash(password, salt=salt, iterations=PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${key.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iterations_s, salt_hex, hash_hex = stored.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iterations_s)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
        actual = _derive_password_hash(password, salt=salt, iterations=iterations)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def generate_access_token() -> str:
    return secrets.token_urlsafe(32)


def generate_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def create_access_token(db: Session, *, user_id: int) -> Tuple[str, dt.datetime]:
    token = generate_access_token()
    token_hash = hash_token(token)
    expires_at = _utcnow() + dt.timedelta(seconds=ACCESS_TTL_SECONDS)
    db.add(
        models.AccessToken(
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
    )
    db.commit()
    return token, expires_at


def create_refresh_token(db: Session, *, user_id: int) -> Tuple[str, dt.datetime]:
    token = generate_refresh_token()
    token_hash = hash_token(token)
    expires_at = _utcnow() + dt.timedelta(seconds=REFRESH_TTL_SECONDS)
    db.add(
        models.RefreshToken(
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
    )
    db.commit()
    return token, expires_at


def revoke_access_token(db: Session, *, token_hash: str) -> None:
    db.query(models.AccessToken).filter(models.AccessToken.token_hash == token_hash).update(
        {"revoked_at": _utcnow()}
    )
    db.commit()


def revoke_refresh_token(db: Session, *, token_hash: str) -> None:
    db.query(models.RefreshToken).filter(models.RefreshToken.token_hash == token_hash).update(
        {"revoked_at": _utcnow()}
    )
    db.commit()


def seed_roles_and_admin(db: Session) -> None:
    """Seed roles + protected svc-apppilot user; bootstrap admin when missing.

    Order matters: roles first, then admin bootstrap (keyed on admin-role users,
    not total User count — svc-apppilot must not block bootstrap), then always
    ensure svc-apppilot exists even on upgrades of existing DBs.
    """
    def _ensure_role(name: str) -> models.Role:
        role = db.query(models.Role).filter(models.Role.name == name).first()
        if not role:
            db.add(models.Role(name=name))
            db.commit()
            role = db.query(models.Role).filter(models.Role.name == name).first()
        if role is None:
            raise RuntimeError(f"Failed to create/find the '{name}' role during seeding.")
        return role

    admin_role = _ensure_role("admin")
    _ensure_role("viewer")
    apppilot_role = _ensure_role("apppilot")

    # Bootstrap admin only when no user with the admin role exists yet.
    admin_user_exists = (
        db.query(models.User).filter(models.User.role_id == admin_role.id).count() > 0
    )
    if not admin_user_exists:
        bootstrap_username = os.getenv("WEAVERAI_ADMIN_USERNAME", "admin")
        bootstrap_password = os.getenv("WEAVERAI_ADMIN_PASSWORD", "admin")
        if not bootstrap_password:
            raise RuntimeError(
                "WEAVERAI_ADMIN_PASSWORD is empty; refusing to bootstrap default admin."
            )

        admin_user = (
            db.query(models.User).filter(models.User.username == bootstrap_username).first()
        )
        if admin_user:
            admin_user.role_id = admin_role.id
            admin_user.is_active = True
            db.commit()
        else:
            db.add(
                models.User(
                    username=bootstrap_username,
                    email=None,
                    password_hash=hash_password(bootstrap_password),
                    is_active=True,
                    role_id=admin_role.id,
                )
            )
            db.commit()

    # Always ensure the protected AppPilot service user (idempotent).
    svc = db.query(models.User).filter(models.User.username == "svc-apppilot").first()
    if svc:
        if svc.role_id != apppilot_role.id or not svc.is_active:
            svc.role_id = apppilot_role.id
            svc.is_active = True
            db.commit()
    else:
        db.add(
            models.User(
                username="svc-apppilot",
                email=None,
                # Random throwaway secret — local password login is intentionally impossible.
                password_hash=hash_password(secrets.token_urlsafe(32)),
                is_active=True,
                role_id=apppilot_role.id,
            )
        )
        db.commit()


# Query-param token fallback is scoped to these two SSE routes (install-progress
# and the Platform Assistant conversation stream), both consumed via <EventSource>,
# which cannot attach an Authorization header. Any wider allowlist reintroduces the
# leak risk of tokens landing in proxy/access logs, browser history, or Referer headers.
_QUERY_TOKEN_ALLOWED_PATH_RE = re.compile(
    r"^/api/installations/[^/]+/stream$"
    r"|^/api/assistant/conversations/[^/]+/stream$"
)


def get_token_from_request(request) -> Optional[str]:
    auth_header = request.headers.get("Authorization") or request.headers.get("authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        return auth_header.split(" ", 1)[1].strip()
    if request.method == "GET" and _QUERY_TOKEN_ALLOWED_PATH_RE.match(request.url.path):
        qp = request.query_params.get("access_token")
        if qp:
            return qp
    return None


SERVICE_TOKEN_PREFIX = "wpat_"


def generate_service_token() -> str:
    return SERVICE_TOKEN_PREFIX + secrets.token_urlsafe(40)


def authenticate_service_token(db: Session, *, token: str) -> Optional[models.User]:
    token_hash = hash_token(token)
    st = (
        db.query(models.ServiceToken)
        .filter(models.ServiceToken.token_hash == token_hash)
        .filter(models.ServiceToken.revoked_at.is_(None))
        .first()
    )
    if not st:
        return None
    if st.expires_at is not None and normalize_to_utc(st.expires_at) <= _utcnow():
        return None

    role = db.query(models.Role).filter(models.Role.id == st.role_id).first()
    if not role:
        return None

    try:
        st.last_used_at = _utcnow()
        db.commit()
    except Exception:
        db.rollback()

    if st.created_by_user_id is not None:
        user = (
            db.query(models.User)
            .filter(models.User.id == st.created_by_user_id)
            .filter(models.User.is_active == True)  # noqa: E712
            .first()
        )
        if user and user.role_id == st.role_id:
            return user

    return (
        db.query(models.User)
        .filter(models.User.role_id == st.role_id)
        .filter(models.User.is_active == True)  # noqa: E712
        .first()
    )


def authenticate_access_token(db: Session, *, token: str) -> Optional[models.User]:
    if token.startswith(SERVICE_TOKEN_PREFIX):
        return authenticate_service_token(db, token=token)

    token_hash = hash_token(token)
    access = (
        db.query(models.AccessToken)
        .filter(models.AccessToken.token_hash == token_hash)
        .filter(models.AccessToken.revoked_at.is_(None))
        .first()
    )
    if not access:
        return None
    if normalize_to_utc(access.expires_at) <= _utcnow():
        return None
    user = db.query(models.User).filter(models.User.id == access.user_id).first()
    if not user or not user.is_active:
        return None
    return user
