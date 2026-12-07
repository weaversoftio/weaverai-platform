"""Where the "Credentials" button on an app page should point.

Passwords stay in Vaultwarden (end-to-end encrypted; the platform can't read
them). The UI only deep-links to the vault, searching for the app's name.
"""

from typing import Optional

_DISABLED = {"off", "none", "false", "disabled", "0"}


def resolve_vaultwarden_url(configured: Optional[str], request_host: Optional[str]) -> str:
    """Vault base URL without a trailing slash, or "" to hide the button.

    * ``VAULTWARDEN_URL`` set -> use it (``off``/``none``/... disables the button).
    * otherwise derive ``https://vaultwarden.<rest>`` from a host with at least
      three labels, e.g. ``weaverai.platform.example.io`` ->
      ``https://vaultwarden.platform.example.io``. Hosts like ``localhost`` or
      ``example.com`` yield "".
    """
    value = (configured or "").strip()
    if value:
        if value.lower() in _DISABLED:
            return ""
        return value.rstrip("/")

    host = (request_host or "").split(",")[0].strip().split(":")[0].lower()
    labels = [part for part in host.split(".") if part]
    if len(labels) < 3 or all(part.isdigit() for part in labels):
        return ""  # bare host / IP address: can't guess the vault's name
    return "https://vaultwarden." + ".".join(labels[1:])
