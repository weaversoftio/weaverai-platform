"""Registry (Zot) Basic-auth helpers shared by registry tools, publish probe, and CI secrets.

When REGISTRY_USERNAME + REGISTRY_PASSWORD are set on the dev-mcp pod, every
Registry HTTP API v2 call authenticates. Empty credentials keep the previous
anonymous behaviour for open registries.
"""

from __future__ import annotations

import os
from typing import Optional


def registry_basic_auth() -> Optional[tuple[str, str]]:
    user = os.environ.get("REGISTRY_USERNAME", "").strip()
    password = os.environ.get("REGISTRY_PASSWORD", "").strip()
    if user and password:
        return user, password
    return None
