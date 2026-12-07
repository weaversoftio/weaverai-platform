"""Per-app "Credentials" link (a Vaultwarden item) for the app pages.

Effective link, in order: admin override stored in the platform DB, then an
optional ``credentials_url`` key in the app's pipeline.yaml (catalog default),
then nothing (the UI falls back to a vault search). Passwords are never stored
or read here -- this is only a URL.
"""

from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

MAX_LEN = 2000


def validate_credentials_url(raw: Optional[str]) -> Optional[str]:
    """Return a cleaned https URL, or None for empty. Raises ValueError if invalid."""
    value = (raw or "").strip()
    if not value:
        return None
    if len(value) > MAX_LEN:
        raise ValueError(f"Link is too long (max {MAX_LEN} characters)")
    if any(ch.isspace() or ord(ch) < 32 for ch in value):
        raise ValueError("Link must not contain spaces or control characters")
    parsed = urlparse(value)
    if parsed.scheme.lower() != "https" or not parsed.netloc or not parsed.hostname:
        raise ValueError("Link must be a full https:// URL")
    if parsed.username or parsed.password:
        raise ValueError("Link must not contain credentials")
    return value


def catalog_default(pipeline_value: Any) -> Optional[str]:
    """The pipeline.yaml default, or None when absent/invalid (never raises)."""
    if not isinstance(pipeline_value, str):
        return None
    try:
        return validate_credentials_url(pipeline_value)
    except ValueError:
        return None


def credentials_fields(default_url: Optional[str], override: Optional[str]) -> Dict[str, Optional[str]]:
    """Fields to merge into ComponentResponse: effective URL and where it came from."""
    if override:
        return {"credentials_url": override, "credentials_url_source": "override"}
    if default_url:
        return {"credentials_url": default_url, "credentials_url_source": "catalog"}
    return {"credentials_url": None, "credentials_url_source": None}


def effective(default_url: Optional[str], override: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    f = credentials_fields(default_url, override)
    return f["credentials_url"], f["credentials_url_source"]
