import datetime as dt
import logging
from typing import Any, Dict, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session as DbSession

from app.config import settings
from app.database import get_db
from app import models
from app.services import auth_service, identity_assertion, password_login_service
from app.services.password_login_service import client_ip

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def get_role_name(db: DbSession, user: models.User) -> str:
    role = db.query(models.Role).filter(models.Role.id == user.role_id).first()
    return role.name if role else "viewer"


COOKIE_NAME = "waip_session"
COOKIE_MAX_AGE = auth_service.SESSION_TTL_SECONDS


class AuthConfigResponse(BaseModel):
    sso_enabled: bool
    local_login_enabled: bool
    keycloak_users_admin_url: Optional[str] = None
    # Email/username + password against Keycloak (POST /api/auth/password-login).
    password_login_enabled: bool = False


def password_login_enabled() -> bool:
    return bool(settings.keycloak_password_login_enabled and auth_service.keycloak_enabled())


class MeResponse(BaseModel):
    user: dict
    role: str


def _get_current_user_from_request(request: Request, db: DbSession):
    if auth_service.keycloak_enabled():
        session_id = auth_service.get_session_cookie(request)
        if session_id:
            session = auth_service.get_session(db, session_id)
            if session and auth_service.refresh_session_if_needed(db, session):
                return session, "session"

        token = auth_service.get_token_from_request(request)
        if token:
            # Keycloak JWTs validate as bearer_keycloak; local/service opaque
            # tokens (issued by /api/auth/login or service tokens) fall back to
            # authenticate_access_token — mirroring authz_middleware, so local
            # login keeps working while Keycloak is enabled (this endpoint is
            # exempt from the middleware, so without this fallback /api/auth/me
            # 401s for local tokens and reload drops the user to login).
            if not token.startswith(auth_service.SERVICE_TOKEN_PREFIX):
                try:
                    claims = auth_service.validate_keycloak_token(token)
                    return claims, "bearer_keycloak"
                except Exception:
                    pass
            user = auth_service.authenticate_access_token(db, token=token)
            if user:
                return user, "legacy"
        return None, None

    # Local / no-Keycloak: still honor waip_session cookies.
    session_id = auth_service.get_session_cookie(request)
    if session_id:
        session = auth_service.get_session(db, session_id)
        if session:
            return session, "session"

    token = auth_service.get_token_from_request(request)
    if not token:
        return None, None
    user = auth_service.authenticate_access_token(db, token=token)
    return user, "legacy"


@router.get("/config", response_model=AuthConfigResponse)
def auth_config():
    sso_enabled = auth_service.keycloak_enabled()
    return AuthConfigResponse(
        sso_enabled=sso_enabled,
        local_login_enabled=auth_service.local_login_enabled(),
        keycloak_users_admin_url=auth_service.keycloak_admin_users_url() if sso_enabled else None,
        password_login_enabled=password_login_enabled(),
    )


@router.get("/oidc/start")
def oidc_start(return_to: str = "/", idp_hint: str = ""):
    if not auth_service.keycloak_enabled():
        raise HTTPException(status_code=503, detail="SSO is not configured on this instance")

    code_verifier, code_challenge = auth_service.generate_pkce_pair()
    state = auth_service.generate_state()
    signed_state = auth_service.sign_state(state)

    import urllib.parse
    params_dict = {
        "client_id": auth_service.KEYCLOAK_CLIENT_ID,
        "response_type": "code",
        "scope": "openid email profile",
        "redirect_uri": auth_service.OIDC_REDIRECT_URI,
        "state": signed_state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    # Keycloak identity-provider alias (e.g. google) when brokers are configured.
    hint = (idp_hint or "").strip().lower()
    if hint in ("google", "google-oidc"):
        params_dict["kc_idp_hint"] = "google"
    params = urllib.parse.urlencode(params_dict)
    auth_url = f"{auth_service.KEYCLOAK_ISSUER_URL}/protocol/openid-connect/auth?{params}"

    response = RedirectResponse(url=auth_url, status_code=302)
    _set_temp_cookie(response, "oidc_state", state, max_age=600)
    _set_temp_cookie(response, "oidc_verifier", code_verifier, max_age=600)
    _set_temp_cookie(response, "oidc_return_to", return_to, max_age=600)
    return response


@router.get("/oidc/callback")
def oidc_callback(
    code: str,
    state: str,
    request: Request,
    db: DbSession = Depends(get_db),
):
    if not auth_service.keycloak_enabled():
        raise HTTPException(status_code=503, detail="SSO is not configured on this instance")

    stored_state = request.cookies.get("oidc_state", "")
    code_verifier = request.cookies.get("oidc_verifier", "")
    return_to = request.cookies.get("oidc_return_to", "/")

    if not stored_state or not auth_service.verify_state(state, stored_state):
        raise HTTPException(status_code=400, detail="Invalid state parameter")
    if not code_verifier:
        raise HTTPException(status_code=400, detail="Missing PKCE verifier")

    try:
        tokens = auth_service.exchange_code_for_tokens(code, code_verifier)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Token exchange failed: {exc}") from exc

    try:
        claims = auth_service.validate_keycloak_token(tokens["access_token"])
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Token validation failed: {exc}") from exc

    _revoke_previous_session(request, db)
    session_id, _role, _username = _create_session_from_tokens(db, tokens, claims)

    redirect = RedirectResponse(url=return_to, status_code=302)
    _set_session_cookie(redirect, session_id)
    _clear_temp_cookie(redirect, "oidc_state")
    _clear_temp_cookie(redirect, "oidc_verifier")
    _clear_temp_cookie(redirect, "oidc_return_to")
    return redirect


def _create_session_from_tokens(
    db: DbSession,
    tokens: Dict[str, Any],
    claims: Dict[str, Any],
) -> Tuple[str, str, str]:
    """Server-side session for a validated Keycloak token set.

    Shared by the OIDC callback and password login. Returns (session_id, role, username).
    """
    role = auth_service.extract_role_from_claims(claims)
    if not role:
        raise HTTPException(status_code=403, detail="No platform role assigned in Keycloak")

    expires_in = tokens.get("expires_in", 300)
    access_token_expires_at = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=expires_in)
    username = claims.get("preferred_username", claims["sub"])
    session_id = auth_service.create_session(
        db,
        user_sub=claims["sub"],
        username=username,
        email=claims.get("email"),
        # Strictly boolean true — a missing claim or a "true" string does not count.
        email_verified=claims.get("email_verified") is True,
        role=role,
        access_token=tokens["access_token"],
        refresh_token=tokens.get("refresh_token"),
        access_token_expires_at=access_token_expires_at,
    )
    return session_id, role, username


def _revoke_previous_session(request: Request, db: DbSession) -> None:
    """A successful login replaces whatever session the browser still holds:
    delete it server-side so it can't be reused; the new cookie overwrites the old one."""
    old_id = auth_service.get_session_cookie(request)
    if not old_id:
        return
    try:
        auth_service.revoke_session(db, old_id)
    except Exception:
        db.rollback()
        logger.warning("login: could not revoke previous session", exc_info=True)


def _set_session_cookie(response: Response, session_id: str, *, max_age: int = COOKIE_MAX_AGE) -> None:
    session_cookie_kwargs: Dict[str, Any] = dict(
        key=COOKIE_NAME,
        value=session_id,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=auth_service.OIDC_REDIRECT_URI.startswith("https"),
    )
    _session_domain = _cookie_domain()
    if _session_domain:
        session_cookie_kwargs["domain"] = _session_domain
    response.set_cookie(**session_cookie_kwargs)


class PasswordLoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=254)  # email or username
    password: str = Field(..., min_length=1, max_length=256)


class PasswordLoginResponse(BaseModel):
    status: Literal["ok"]
    role: Optional[str] = None
    username: Optional[str] = None


INVALID_CREDENTIALS = "Invalid email or password"
FINISH_WITH_SSO = "Please sign in with SSO to finish setting up your account"
LOGIN_UNAVAILABLE = "Sign-in is temporarily unavailable. Please try again shortly."


@router.post(
    "/password-login",
    response_model=PasswordLoginResponse,
    response_model_exclude_none=True,
)
def password_login(
    body: PasswordLoginRequest,
    request: Request,
    response: Response,
    db: DbSession = Depends(get_db),
):
    """Email/username + password sign-in against Keycloak (ROPC). Public route.

    Creates the same server-side session + ``waip_session`` cookie as the OIDC
    callback. Accounts with pending required actions (e.g. a temporary password)
    finish setup via SSO.
    """
    if not password_login_enabled():
        raise HTTPException(status_code=404, detail="Not Found")
    response.headers["Cache-Control"] = "no-store"

    login = body.username.strip()
    if not password_login_service.allow_attempt(login, client_ip(request)):
        raise HTTPException(
            status_code=429, detail="Too many sign-in attempts. Please try again in a few minutes."
        )

    try:
        outcome, tokens = password_login_service.ropc(login, body.password)
        if outcome == password_login_service.SETUP_REQUIRED:
            raise HTTPException(status_code=403, detail=FINISH_WITH_SSO)
    except password_login_service.LoginUnavailableError as exc:
        raise HTTPException(status_code=503, detail=LOGIN_UNAVAILABLE) from exc

    if outcome == password_login_service.DISABLED:
        raise HTTPException(status_code=403, detail="This account is disabled")
    if outcome != password_login_service.OK:
        raise HTTPException(status_code=401, detail=INVALID_CREDENTIALS)

    try:
        claims = auth_service.validate_keycloak_token(tokens["access_token"])
    except Exception as exc:
        logger.error("password-login: token validation failed: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail=LOGIN_UNAVAILABLE) from exc

    _revoke_previous_session(request, db)
    session_id, role, username = _create_session_from_tokens(db, tokens, claims)
    _set_session_cookie(response, session_id)
    return PasswordLoginResponse(status="ok", role=role, username=username)


class AuthLogoutRequest(BaseModel):
    refresh_token: Optional[str] = None
    # Where Keycloak sends the browser after logging out (must be a registered
    # "valid post logout redirect URI" on the client).
    post_logout_redirect_uri: Optional[str] = None


@router.post("/logout")
def logout(body: AuthLogoutRequest, request: Request, response: Response, db: DbSession = Depends(get_db)):
    if auth_service.keycloak_enabled():
        session_id = auth_service.get_session_cookie(request)
        id_token_hint: Optional[str] = None
        if session_id:
            # The session stores no id_token; mint one from the refresh token so
            # Keycloak ends the SSO session without its confirmation page.
            session = auth_service.get_session(db, session_id)
            if session is not None and session.refresh_token:
                try:
                    id_token_hint = auth_service.refresh_keycloak_token(session.refresh_token).get("id_token")
                except Exception:
                    logger.info("logout: could not obtain id_token_hint", exc_info=True)
            auth_service.revoke_session(db, session_id)
        _logout_domain = _cookie_domain()
        if _logout_domain:
            response.delete_cookie(COOKIE_NAME, domain=_logout_domain)
        else:
            response.delete_cookie(COOKIE_NAME)
        logout_url = auth_service.build_keycloak_logout_url(
            id_token_hint=id_token_hint,
            post_logout_redirect=body.post_logout_redirect_uri,
            client_id=auth_service.KEYCLOAK_CLIENT_ID,
        )
        return {"success": True, "logout_url": logout_url}

    token = auth_service.get_token_from_request(request)
    if token:
        auth_service.revoke_access_token(db, token_hash=auth_service.hash_token(token))
    if body.refresh_token:
        auth_service.revoke_refresh_token(db, token_hash=auth_service.hash_token(body.refresh_token))
    return {"success": True}


@router.get("/me", response_model=MeResponse)
def me(request: Request, db: DbSession = Depends(get_db)):
    obj, source = _get_current_user_from_request(request, db)
    if obj is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")

    if source == "session":
        return MeResponse(
            user={"sub": obj.user_sub, "username": obj.username, "email": obj.email},
            role=obj.role,
        )

    if source == "bearer_keycloak":
        role = auth_service.extract_role_from_claims(obj)
        if not role:
            raise HTTPException(status_code=403, detail="No platform role assigned")
        return MeResponse(
            user={
                "sub": obj.get("sub"),
                "username": obj.get("preferred_username"),
                "email": obj.get("email"),
            },
            role=role,
        )

    role_record = db.query(models.Role).filter(models.Role.id == obj.role_id).first()
    return MeResponse(
        user={"id": obj.id, "username": obj.username, "email": obj.email},
        role=role_record.name if role_record else "viewer",
    )


class AuthLoginRequest(BaseModel):
    username: str
    password: str


class AuthRefreshRequest(BaseModel):
    refresh_token: str


class AuthTokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in_seconds: int
    role: Optional[str] = None
    user: Optional[dict] = None


@router.post("/login", response_model=AuthTokenResponse)
def login(body: AuthLoginRequest, db: DbSession = Depends(get_db)):
    if auth_service.keycloak_enabled() and not auth_service.local_login_enabled():
        raise HTTPException(status_code=400, detail="Local login is disabled on this instance")

    user = db.query(models.User).filter(models.User.username == body.username).first()
    if not user or not user.is_active or not auth_service.verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    access_token, expires_at = auth_service.create_access_token(db, user_id=user.id)
    refresh_token, _ = auth_service.create_refresh_token(db, user_id=user.id)
    expires_in = max(0, int((expires_at - dt.datetime.now(dt.timezone.utc)).total_seconds()))
    role = db.query(models.Role).filter(models.Role.id == user.role_id).first()
    return AuthTokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in_seconds=expires_in,
        role=role.name if role else None,
        user={"id": user.id, "username": user.username, "email": user.email},
    )


@router.post("/refresh", response_model=AuthTokenResponse)
def refresh(body: AuthRefreshRequest, db: DbSession = Depends(get_db)):
    if auth_service.keycloak_enabled() and not auth_service.local_login_enabled():
        raise HTTPException(status_code=400, detail="Local refresh is disabled on this instance")

    token_hash = auth_service.hash_token(body.refresh_token)
    stored = (
        db.query(models.RefreshToken)
        .filter(models.RefreshToken.token_hash == token_hash, models.RefreshToken.revoked_at.is_(None))
        .first()
    )
    if not stored or auth_service.normalize_to_utc(stored.expires_at) <= dt.datetime.now(dt.timezone.utc):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired refresh token")

    auth_service.revoke_refresh_token(db, token_hash=token_hash)
    user = db.query(models.User).filter(models.User.id == stored.user_id).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    access_token, expires_at = auth_service.create_access_token(db, user_id=user.id)
    new_refresh, _ = auth_service.create_refresh_token(db, user_id=user.id)
    expires_in = max(0, int((expires_at - dt.datetime.now(dt.timezone.utc)).total_seconds()))
    role = db.query(models.Role).filter(models.Role.id == user.role_id).first()
    return AuthTokenResponse(
        access_token=access_token,
        refresh_token=new_refresh,
        expires_in_seconds=expires_in,
        role=role.name if role else None,
        user={"id": user.id, "username": user.username, "email": user.email},
    )


class ServiceTokenCreateRequest(BaseModel):
    name: str
    role: str = "admin"
    expires_in_days: Optional[int] = None


class ServiceTokenCreateResponse(BaseModel):
    id: int
    name: str
    role: str
    token: str
    expires_at: Optional[dt.datetime] = None
    owner_username: Optional[str] = None


class ServiceTokenInfo(BaseModel):
    id: int
    name: str
    role: str
    created_at: dt.datetime
    last_used_at: Optional[dt.datetime] = None
    expires_at: Optional[dt.datetime] = None
    revoked_at: Optional[dt.datetime] = None
    owner_username: Optional[str] = None


def _require_admin(db: DbSession, user: models.User) -> None:
    role = db.query(models.Role).filter(models.Role.id == user.role_id).first()
    if not role or role.name != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required")


def get_current_user(request: Request, db: DbSession = Depends(get_db)) -> models.User:
    obj, source = _get_current_user_from_request(request, db)
    if source == "legacy" and obj is not None:
        return obj

    if source == "session":
        if obj.role != "admin":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required")
        proxy = (
            db.query(models.User)
            .join(models.Role, models.User.role_id == models.Role.id)
            .filter(models.Role.name == "admin", models.User.is_active == True)  # noqa: E712
            .first()
        )
        if not proxy:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="No admin user in database")
        return proxy

    if source == "bearer_keycloak":
        role = auth_service.extract_role_from_claims(obj)
        if role != "admin":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required")
        proxy = (
            db.query(models.User)
            .join(models.Role, models.User.role_id == models.Role.id)
            .filter(models.Role.name == "admin", models.User.is_active == True)  # noqa: E712
            .first()
        )
        if not proxy:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="No admin user in database")
        return proxy

    token = auth_service.get_token_from_request(request)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    user = auth_service.authenticate_access_token(db, token=token)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")
    return user


@router.post("/tokens", response_model=ServiceTokenCreateResponse)
def create_service_token(
    body: ServiceTokenCreateRequest,
    request: Request,
    current_user: models.User = Depends(get_current_user),
    db: DbSession = Depends(get_db),
):
    _require_admin(db, current_user)
    if body.role not in ("admin", "viewer", "apppilot"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Role must be one of: admin, viewer, apppilot (got '{body.role}')",
        )
    # The person the token acts for. current_user can't tell: for Keycloak sessions it is
    # the first admin's row. The MCP proxy asserts this owner to MCP servers.
    principal, _source = _get_current_user_from_request(request, db)
    owner = identity_assertion.identity_of(principal, request, db)
    role = db.query(models.Role).filter(models.Role.name == body.role).first()
    if not role:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown role '{body.role}'")

    plaintext = auth_service.generate_service_token()
    token_hash = auth_service.hash_token(plaintext)
    expires_at = None
    if body.expires_in_days and body.expires_in_days > 0:
        expires_at = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=body.expires_in_days)

    st = models.ServiceToken(
        name=body.name,
        token_hash=token_hash,
        role_id=role.id,
        created_by_user_id=current_user.id,
        owner_username=owner.username if owner else None,
        owner_email=owner.email if owner else None,
        expires_at=expires_at,
    )
    db.add(st)
    db.commit()
    db.refresh(st)
    return ServiceTokenCreateResponse(
        id=st.id, name=st.name, role=role.name, token=plaintext, expires_at=expires_at,
        owner_username=st.owner_username,
    )


@router.get("/tokens", response_model=list[ServiceTokenInfo])
def list_service_tokens(
    current_user: models.User = Depends(get_current_user),
    db: DbSession = Depends(get_db),
):
    _require_admin(db, current_user)
    rows = db.query(models.ServiceToken).order_by(models.ServiceToken.id.desc()).all()
    role_by_id = {r.id: r.name for r in db.query(models.Role).all()}
    return [
        ServiceTokenInfo(
            id=st.id,
            name=st.name,
            role=role_by_id.get(st.role_id, "unknown"),
            created_at=st.created_at,
            last_used_at=st.last_used_at,
            expires_at=st.expires_at,
            revoked_at=st.revoked_at,
            owner_username=st.owner_username,
        )
        for st in rows
    ]


@router.get("/jwks.json")
def identity_jwks(db: DbSession = Depends(get_db)):
    """Public keys for X-WAIP-Identity, the signed caller identity the MCP proxy sends to
    MCP servers. Public (the whole /api/auth prefix skips the authz middleware)."""
    return identity_assertion.jwks(db)


@router.delete("/tokens/{token_id}")
def revoke_service_token(
    token_id: int,
    current_user: models.User = Depends(get_current_user),
    db: DbSession = Depends(get_db),
):
    _require_admin(db, current_user)
    st = db.query(models.ServiceToken).filter(models.ServiceToken.id == token_id).first()
    if not st:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Token not found")
    st.revoked_at = dt.datetime.now(dt.timezone.utc)
    db.commit()
    return {"success": True}


def _cookie_domain() -> Optional[str]:
    """Share cookies across platform.example.com / api.platform.example.com when callback uses platform host."""
    uri = auth_service.OIDC_REDIRECT_URI or ""
    if "://" not in uri:
        return None
    host = uri.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0]
    if host.count(".") >= 2:
        return "." + host.split(".", 1)[1]
    return None


def _set_temp_cookie(response, name: str, value: str, max_age: int = 600):
    secure = auth_service.OIDC_REDIRECT_URI.startswith("https")
    kwargs = dict(max_age=max_age, httponly=True, samesite="lax", secure=secure)
    domain = _cookie_domain()
    if domain:
        kwargs["domain"] = domain
    response.set_cookie(key=name, value=value, **kwargs)


def _clear_temp_cookie(response, name: str):
    kwargs = {}
    domain = _cookie_domain()
    if domain:
        kwargs["domain"] = domain
    response.delete_cookie(key=name, **kwargs)
