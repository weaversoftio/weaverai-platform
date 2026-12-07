#!/usr/bin/env python3
"""Compare backend OpenAPI surface to MCP tool coverage; generate stubs.

Usage:
    WAIP_BASE_URL=http://localhost:9000 python scripts/sync_from_openapi.py [--write]

Without --write, prints a coverage report only. With --write, regenerates
`src/waip_mcp/tools/_generated.py` with one tool stub per missing endpoint.

Coverage detection:
  1. Tools tagged with `@endpoint(method, path)` -> exact match.
  2. Source scan: any `request("METHOD", "/api/...")` call in tools/*.py.
  3. Streaming endpoints handled via `_client().stream("METHOD", "/api/...")`.

Path normalization: braces collapsed to `{}` before comparing
(`/x/{id}` and `/x/{int(id)}` both become `/x/{}`).
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Iterable


HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src" / "waip_mcp"
TOOLS_DIR = SRC / "tools"
GENERATED = TOOLS_DIR / "_generated.py"


# Public endpoints, user feedback and raw storage are human-facing, not MCP tools.
EXCLUDED_PATH_PREFIXES = (
    "/api/public/",
    "/api/feedback",
    "/api/storage",
)

PLACEHOLDER_RE = re.compile(r"\{[^}]+\}")


def normalize(path: str) -> str:
    return PLACEHOLDER_RE.sub("{}", path).rstrip("/") or "/"


# ---------------------------------------------------------------------------
# Source scanning
# ---------------------------------------------------------------------------


# request("METHOD", "/api/path/{x}/...")
REQ_RE = re.compile(
    r"""request\(\s*
        ["'](?P<method>GET|POST|PUT|PATCH|DELETE)["']\s*,\s*
        f?["'](?P<path>/api/[^"']+)["']
    """,
    re.VERBOSE,
)

# c.stream("METHOD", f"/api/...") or .request("METHOD", f"/api/...")
STREAM_RE = re.compile(
    r"""\.(?:stream|request)\(\s*
        ["'](?P<method>GET|POST|PUT|PATCH|DELETE)["']\s*,\s*
        f?["'](?P<path>/api/[^"']+)["']
    """,
    re.VERBOSE,
)


def scan_tool_sources() -> set[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    for py in TOOLS_DIR.glob("*.py"):
        if py.name.startswith("_"):
            # skip _generated.py and dunders
            continue
        text = py.read_text()
        for rgx in (REQ_RE, STREAM_RE):
            for m in rgx.finditer(text):
                out.add((m.group("method").upper(), normalize(m.group("path"))))
    return out


# ---------------------------------------------------------------------------
# OpenAPI parsing
# ---------------------------------------------------------------------------


def fetch_openapi(base_url: str) -> dict:
    import httpx  # local import so --spec mode doesn't require httpx
    url = base_url.rstrip("/") + "/openapi.json"
    r = httpx.get(url, timeout=30.0, verify=os.getenv("WAIP_TLS_VERIFY", "true").lower() != "false")
    r.raise_for_status()
    return r.json()


def openapi_endpoints(spec: dict) -> list[dict]:
    paths = spec.get("paths") or {}
    out: list[dict] = []
    for path, ops in paths.items():
        if not path.startswith("/api/"):
            continue
        if path.startswith(EXCLUDED_PATH_PREFIXES):
            continue
        for method, op in ops.items():
            if method.lower() not in {"get", "post", "put", "patch", "delete"}:
                continue
            out.append(
                {
                    "method": method.upper(),
                    "path": path,
                    "norm": normalize(path),
                    "operation_id": op.get("operationId"),
                    "summary": op.get("summary"),
                    "tags": op.get("tags") or [],
                    "parameters": op.get("parameters") or [],
                    "request_body": op.get("requestBody"),
                }
            )
    return out


# ---------------------------------------------------------------------------
# Codegen
# ---------------------------------------------------------------------------


def slug(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", text or "").strip("_").lower()
    return s or "x"


def derive_name(ep: dict) -> str:
    if ep.get("operation_id"):
        return slug(ep["operation_id"])[:60]
    tag = (ep.get("tags") or ["api"])[0]
    method = ep["method"].lower()
    # Build from path components, skipping /api/<tag>/
    p = ep["path"]
    p = re.sub(r"^/api/", "", p)
    parts = [seg for seg in p.split("/") if seg and not seg.startswith("{")]
    return slug(f"{tag}_{method}_" + "_".join(parts))[:60]


def emit_function(ep: dict, name: str) -> str:
    method = ep["method"]
    path = ep["path"]
    has_body = method in {"POST", "PUT", "PATCH"}

    path_params = [seg.strip("{}") for seg in re.findall(r"\{([^}]+)\}", path)]
    query_params = [
        p["name"]
        for p in ep.get("parameters") or []
        if p.get("in") == "query"
    ]

    args = []
    for pp in path_params:
        args.append(f"{slug(pp)}: str")
    for qp in query_params:
        args.append(f"{slug(qp)}: str | None = None")
    if has_body:
        args.append("body: dict | None = None")

    # Path interpolation -- swap original {name} for {slugified_name}
    formatted_path = path
    for pp in path_params:
        formatted_path = formatted_path.replace("{" + pp + "}", "{" + slug(pp) + "}")

    summary = (ep.get("summary") or f"{method} {path}").replace('"""', "'")
    body_lines = [
        f"@endpoint({method!r}, {path!r})",
        f"@mcp.tool",
        f"async def {name}({', '.join(args) or ''}) -> dict:",
        f'    """{summary} (auto-generated)."""',
    ]
    body_lines.append(f'    path = f"{formatted_path}"')
    if query_params:
        body_lines.append("    params = {")
        for qp in query_params:
            body_lines.append(f"        {qp!r}: {slug(qp)},")
        body_lines.append("    }")
        body_lines.append("    params = {k: v for k, v in params.items() if v is not None}")
    else:
        body_lines.append("    params = None")
    if has_body:
        body_lines.append(f"    return await request({method!r}, path, params=params, json=body)")
    else:
        body_lines.append(f"    return await request({method!r}, path, params=params)")
    body_lines.append("")
    body_lines.append("")
    return "\n".join(body_lines)


HEADER = '''"""Auto-generated MCP tool stubs for backend endpoints lacking a hand-written wrapper.

Regenerate via `python scripts/sync_from_openapi.py --write`. Do not hand-edit;
hand-promote a stub by deleting it here and adding a real tool elsewhere.
"""

from ..client import endpoint, request
from ..server import mcp


'''


def write_generated(missing: list[dict]) -> int:
    used: dict[str, int] = defaultdict(int)
    parts: list[str] = []
    for ep in missing:
        base = derive_name(ep)
        used[base] += 1
        n = base if used[base] == 1 else f"{base}_{used[base]}"
        parts.append(emit_function(ep, n))
    GENERATED.write_text(HEADER + "".join(parts))
    return len(missing)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main(argv: Iterable[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="Write tools/_generated.py")
    ap.add_argument(
        "--base-url",
        default=os.getenv("WAIP_BASE_URL", "http://localhost:9000"),
    )
    ap.add_argument(
        "--spec",
        help="Path to a local openapi.json (skips HTTP fetch)",
    )
    args = ap.parse_args(list(argv) if argv is not None else None)

    if args.spec:
        import json
        print(f"Loading spec from {args.spec} ...", file=sys.stderr)
        spec = json.loads(Path(args.spec).read_text())
    else:
        print(f"Fetching {args.base_url}/openapi.json ...", file=sys.stderr)
        spec = fetch_openapi(args.base_url)
    endpoints = openapi_endpoints(spec)
    covered = scan_tool_sources()

    seen_norm = {(ep["method"], ep["norm"]) for ep in endpoints}
    covered_in_spec = covered & seen_norm

    missing: list[dict] = []
    seen_keys: set[tuple[str, str]] = set()
    for ep in endpoints:
        key = (ep["method"], ep["norm"])
        if key in covered:
            continue
        if key in seen_keys:
            continue
        seen_keys.add(key)
        missing.append(ep)

    print(f"Backend endpoints     : {len(endpoints)}")
    print(f"Covered (matched spec): {len(covered_in_spec)}")
    print(f"Missing               : {len(missing)}")

    if missing:
        print("\nMissing endpoints:")
        for ep in missing[:50]:
            print(f"  {ep['method']:6s} {ep['path']}  ({ep.get('operation_id') or ''})")
        if len(missing) > 50:
            print(f"  ... +{len(missing) - 50} more")

    if args.write:
        n = write_generated(missing)
        print(f"\nWrote {GENERATED} ({n} stubs)")
    else:
        print("\n(Dry run -- pass --write to regenerate tools/_generated.py)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
