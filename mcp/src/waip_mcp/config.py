import os

DEFAULT_BASE_URL = "https://weaverai.io"


class Settings:
    base_url: str = os.getenv("WAIP_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
    verify_tls: bool = os.getenv("WAIP_TLS_VERIFY", "true").lower() != "false"
    request_timeout: float = float(os.getenv("WAIP_TIMEOUT_SEC", "60"))
    # Long-lived service token (`wpat_...`). When set, MCP skips interactive
    # auth_login and sends this bearer on every request. Mint via
    # POST /api/auth/tokens (admin only).
    service_token: str | None = os.getenv("WAIP_TOKEN") or None


settings = Settings()
