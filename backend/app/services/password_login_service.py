"""Email/username + password sign-in against Keycloak (Resource Owner Password grant).

Backs ``POST /api/auth/password-login`` (KEYCLOAK_PASSWORD_LOGIN_ENABLED). The
grant runs on the platform OIDC client (KEYCLOAK_CLIENT_ID), which needs
``directAccessGrantsEnabled``. Passwords are never logged.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Any, Deque, Dict, Tuple

import httpx
from fastapi import Request

from app.services import auth_service

logger = logging.getLogger(__name__)

# Outcomes of one ROPC attempt.
OK = "ok"
INVALID = "invalid"  # wrong password, unknown user, no password credential
SETUP_REQUIRED = "setup_required"  # password correct, required actions pending
DISABLED = "disabled"

RATE_LIMIT_ATTEMPTS = 10
RATE_LIMIT_WINDOW_SECONDS = 300
_RATE_LIMIT_MAX_KEYS = 20000


class LoginUnavailableError(Exception):
    """Keycloak unreachable or misconfigured for ROPC (→ 503)."""


class _RateLimiter:
    """Sliding-window attempt counter per key, in-process (per uvicorn worker)."""

    def __init__(self, attempts: int, window: float) -> None:
        self.attempts = attempts
        self.window = window
        self._hits: Dict[Tuple[str, str], Deque[float]] = {}
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def allow(self, key: Tuple[str, str]) -> bool:
        now = time.monotonic()
        cutoff = now - self.window
        with self._lock:
            if len(self._hits) > _RATE_LIMIT_MAX_KEYS:
                for k in [k for k, q in self._hits.items() if not q or q[-1] < cutoff]:
                    del self._hits[k]
            q = self._hits.setdefault(key, deque())
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.attempts:
                return False
            q.append(now)
            return True


rate_limiter = _RateLimiter(RATE_LIMIT_ATTEMPTS, RATE_LIMIT_WINDOW_SECONDS)



def client_ip(request: Request) -> str:
    # The gateway appends the address it saw, so the right-most entry is the only one
    # a client cannot forge; earlier entries are client-supplied.
    parts = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    if parts:
        return parts[-1][:64]
    return request.client.host if request.client else "unknown"


def allow_attempt(username: str, ip: str) -> bool:
    return rate_limiter.allow(((username or "").strip().lower()[:254], ip or "unknown"))


def ropc(username: str, password: str) -> Tuple[str, Dict[str, Any]]:
    """Run one password grant. Returns (outcome, token_response_or_empty)."""
    try:
        resp = httpx.post(
            f"{auth_service.KEYCLOAK_INTERNAL_ISSUER_URL}/protocol/openid-connect/token",
            data={
                "grant_type": "password",
                "client_id": auth_service.KEYCLOAK_CLIENT_ID,
                "client_secret": auth_service.KEYCLOAK_CLIENT_SECRET,
                "username": username,
                "password": password,
                "scope": "openid email profile",
            },
            # Same transport settings as the OIDC code exchange (auth_service).
            verify=False,
            timeout=15,
        )
    except httpx.HTTPError as exc:
        logger.error("password-login: Keycloak unreachable: %s", type(exc).__name__)
        raise LoginUnavailableError("Keycloak unreachable") from exc

    if resp.status_code == 200:
        body = resp.json()
        if not body.get("access_token"):
            raise LoginUnavailableError("Keycloak token response had no access_token")
        return OK, body

    try:
        err = resp.json()
    except ValueError:
        err = {}
    error = str(err.get("error") or "")
    desc = str(err.get("error_description") or "").lower()
    if resp.status_code in (400, 401) and error == "invalid_grant":
        if "not fully set up" in desc:
            return SETUP_REQUIRED, {}
        if desc.startswith("account disabled"):
            return DISABLED, {}
        # "Invalid user credentials", temporarily locked, no password credential, …
        return INVALID, {}
    # unauthorized_client (direct grants off), invalid_client (bad secret), 5xx, …
    logger.error(
        "password-login: Keycloak token endpoint returned %s error=%s", resp.status_code, error or "-"
    )
    raise LoginUnavailableError(f"Keycloak returned {resp.status_code}")
