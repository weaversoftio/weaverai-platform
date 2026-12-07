import asyncio
import json
import time

import httpx

from ..client import _client, _auth_headers, endpoint, request
from ..server import mcp

_TERMINAL = {"completed", "failed", "cancelled", "succeeded", "success", "error"}


@endpoint("GET", "/api/installations/{component_name}/status")
@mcp.tool
async def installations_status(component: str) -> dict:
    """Snapshot of an in-flight install: state, progress, accumulated logs."""
    return await request("GET", f"/api/installations/{component}/status")


@endpoint("POST", "/api/installations/{component_name}/cancel")
@mcp.tool
async def installations_cancel(component: str, run_uninstall: bool = False) -> dict:
    """Kill the install thread. If run_uninstall=True, also runs the uninstall pipeline to clean up partial state."""
    return await request("POST", f"/api/installations/{component}/cancel", json={"run_uninstall": run_uninstall})


@endpoint("GET", "/api/installations/{component_name}/stream")
@mcp.tool
async def installations_stream(
    component: str,
    max_events: int = 500,
    timeout_sec: int = 1800,
) -> dict:
    """Consume the SSE install stream. Returns ordered events plus terminal state.

    Stops at the first 'complete'/'error' SSE event, when `max_events` is hit,
    or at `timeout_sec`. Each event is `{type, ...payload}`.
    """
    events: list[dict] = []
    terminal = None
    started = time.monotonic()
    headers = _auth_headers()

    async with _client() as c:
        try:
            async with c.stream(
                "GET",
                f"/api/installations/{component}/stream",
                headers=headers,
                timeout=httpx.Timeout(timeout_sec, connect=10.0, read=timeout_sec),
            ) as r:
                if r.status_code != 200:
                    body = await r.aread()
                    return {
                        "error": f"HTTP {r.status_code}",
                        "body": body.decode(errors="replace")[:400],
                        "events": events,
                    }
                buf = ""
                async for chunk in r.aiter_text():
                    buf += chunk
                    while "\n\n" in buf:
                        raw, buf = buf.split("\n\n", 1)
                        evt = _parse_sse(raw)
                        if evt:
                            events.append(evt)
                            etype = (evt.get("type") or "").lower()
                            if etype in {"complete", "error"}:
                                terminal = etype
                                break
                    if terminal or len(events) >= max_events:
                        break
                    if time.monotonic() - started >= timeout_sec:
                        break
        except httpx.HTTPError as e:
            return {"error": f"stream error: {e}", "events": events}

    return {
        "events": events,
        "count": len(events),
        "terminal": terminal,
        "timed_out": terminal is None and (time.monotonic() - started >= timeout_sec),
    }


def _parse_sse(block: str) -> dict | None:
    """Parse a single SSE event block (lines separated by \\n)."""
    data_lines: list[str] = []
    event_name: str | None = None
    for line in block.splitlines():
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
        elif line.startswith("event:"):
            event_name = line[6:].strip()
    if not data_lines:
        return None
    payload = "\n".join(data_lines)
    try:
        obj = json.loads(payload)
        if event_name and isinstance(obj, dict) and "type" not in obj:
            obj["type"] = event_name
        return obj
    except ValueError:
        return {"type": event_name or "raw", "data": payload}


@mcp.tool
async def installations_wait(
    component: str,
    timeout_sec: int = 600,
    poll_interval_sec: float = 2.0,
    log_tail_lines: int = 80,
) -> dict:
    """Poll /status until terminal state or timeout. Returns {final_state, progress, logs_tail, duration_sec, timed_out}."""
    deadline = time.monotonic() + timeout_sec
    last: dict = {}
    while True:
        last = await request("GET", f"/api/installations/{component}/status")
        state = (last.get("state") or last.get("status") or "").lower()
        if state in _TERMINAL:
            break
        if time.monotonic() >= deadline:
            return {**_compact(last, log_tail_lines), "timed_out": True}
        await asyncio.sleep(poll_interval_sec)
    return {**_compact(last, log_tail_lines), "timed_out": False, "duration_sec": int(timeout_sec - max(0, deadline - time.monotonic()))}


def _compact(s: dict, tail: int) -> dict:
    logs = s.get("logs") or ""
    if isinstance(logs, list):
        logs = "\n".join(logs)
    lines = logs.splitlines()
    return {
        "final_state": s.get("state") or s.get("status"),
        "progress": s.get("progress"),
        "logs_tail": "\n".join(lines[-tail:]) if lines else "",
        "raw_keys": list(s.keys()),
    }
