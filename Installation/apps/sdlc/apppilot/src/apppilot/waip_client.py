"""Minimal WAIP backend HTTP client for apppilot's own tool implementations.

Simpler than waip_mcp's client.py: WAIP_TOKEN here is always a static wpat_...
service token minted once at platform bootstrap and injected into this pod's
env — there is no interactive-login/refresh path to support.
"""

import os

import httpx

WAIP_BASE_URL = os.environ.get("WAIP_BASE_URL", "http://weaverai-platform-backend.platform.svc:9000").rstrip("/")
WAIP_TOKEN = os.environ.get("WAIP_TOKEN", "")


async def request(method: str, path: str, **kwargs):
    async with httpx.AsyncClient(base_url=WAIP_BASE_URL, timeout=30.0) as c:
        r = await c.request(method, path, headers={"Authorization": f"Bearer {WAIP_TOKEN}"}, **kwargs)
    r.raise_for_status()
    return r.json() if r.content else {}
