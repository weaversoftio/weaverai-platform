"""Wires the platform's already-installed `dev-mcp` server (an MCP Store
`McpEntry`/`McpInstall` giving git clone/read/write/commit/push + Gitea PR/
issue management -- see `Installation/apps/sdlc/dev-mcp/`) into the Platform
Assistant's tool-calling + approval-gating machinery, so the assistant can
work like a code-server against an existing Gitea repo.

Deliberately scoped to dev-mcp specifically, not a generic "any installed
external MCP server" mechanism -- that would need its own per-server risk
classification and UX story. `assistant_tool_domains.ToolDomain`'s `source`/
`server_id` fields are the seam to generalize from later, if ever needed.

Kept as its own module (rather than folded into `assistant_tools.py`) so that
module doesn't need to know anything about the MCP wire protocol, and so this
module can avoid importing `assistant_tools` at module level (it would be a
circular import -- `assistant_tools` will import *this* module to build the
"sdlc" domain's tools). Risk is expressed here as the `"read_only"`/
`"mutating"` string literals directly (matching `assistant_tools.READ_ONLY`/
`MUTATING`'s actual values) rather than importing those constants.
"""
from __future__ import annotations

import functools
import logging
import time
from typing import Any, Awaitable, Callable, Dict, FrozenSet, List, Optional

from sqlalchemy.orm import Session

from app import models
from app.services import mcp_introspect

logger = logging.getLogger(__name__)

DEV_MCP_ENTRY_NAME = "dev-mcp"
SDLC_DOMAIN_KEY = "sdlc"

# dev-mcp is always installed as a `kind: http` MCP Store entry (an in-cluster
# image, not `kind: external`) -- see Installation/apps/sdlc/dev-mcp/README.md's
# publish payload. `mcp_introspect.resolve_target` appends the shared
# mcp-server chart's conventional `/mcp` path for any non-"external" kind.
_DEV_MCP_KIND = "http"


# --- read-only vs mutating classification --------------------------------------

# Tools that only ever read state -- either the real upstream (Gitea/registry/
# S3/CI) or a local, ephemeral per-project git workspace checkout that dev-mcp
# itself manages. Local-workspace-only git operations (clone/pull/checkout) are
# included here on the judgment call that they don't mutate the actual Gitea
# repo state, only a scratch clone dev-mcp maintains -- everything that can
# touch the real Gitea repo, the local filesystem's actual file contents, or a
# shell is unconditionally MUTATING below, regardless of this set.
_READ_ONLY_DEV_MCP_TOOLS: FrozenSet[str] = frozenset({
    # local workspace git (reads/mutates only the ephemeral local checkout)
    "git_status", "git_diff", "git_log", "git_pull", "git_checkout", "git_clone",
    # local workspace file/browse
    "list_files", "read_file", "export_archive",
    # gitea reads
    "gitea_pr_diff", "gitea_list_changed_files", "gitea_get_file", "gitea_issue_list",
    "gitea_branches_list", "gitea_pr_list", "gitea_pr_view",
    # ci / deploy reads
    "ci_status", "ci_logs", "ci_runs_list", "ci_run_watch", "status", "logs",
    # s3 reads
    "s3_buckets_list", "s3_objects_list", "s3_object_head", "s3_object_download",
    # registry reads
    "registry_repos_list", "registry_tags_list", "registry_manifest_inspect",
})

# NEVER move these into _READ_ONLY_DEV_MCP_TOOLS -- they mutate the real repo
# state, the local filesystem's actual contents, run arbitrary shell commands,
# or mint credentials, and are exactly the class of tool the human-approval
# gate exists for.
_ALWAYS_MUTATING_DEV_MCP_TOOLS: FrozenSet[str] = frozenset({
    "write_file", "edit_file", "run_bash", "commit_and_push", "project_create",
    "gitea_pr_create", "gitea_pr_merge", "gitea_post_comment", "gitea_set_labels",
    "gitea_open_issue", "gitea_issue_close",
    "s3_object_presign",  # can mint write-capable URLs
    "s3_object_upload", "s3_object_delete", "registry_tag_delete", "publish",
})


def classify_dev_mcp_tool(name: str) -> str:
    """Fail-safe risk classifier for a dev-mcp tool name: everything not
    explicitly known-read-only defaults to MUTATING, including any future/
    unrecognized dev-mcp tool name."""
    if name in _READ_ONLY_DEV_MCP_TOOLS and name not in _ALWAYS_MUTATING_DEV_MCP_TOOLS:
        return "read_only"
    return "mutating"


# --- installed dev-mcp lookup ---------------------------------------------------


def get_dev_mcp_install(db: Session) -> Optional[models.McpInstall]:
    """Look up the installed dev-mcp McpInstall row. Never raises: returns
    None if dev-mcp isn't installed, isn't ready yet, or has no service_url
    recorded (e.g. still installing)."""
    install = db.query(models.McpInstall).filter_by(entry_name=DEV_MCP_ENTRY_NAME).first()
    if install is None:
        return None
    if install.status != "ready":
        return None
    if not install.service_url:
        return None
    return install


def list_dev_mcp_tools(db: Session) -> List[models.McpTool]:
    """McpTool rows cached for the installed dev-mcp server, or [] if it isn't
    installed/ready. Single source of truth used by both the catalog builder
    and describe_capabilities."""
    install = get_dev_mcp_install(db)
    if install is None:
        return []
    return db.query(models.McpTool).filter_by(install_id=install.id).all()


# --- calling a dev-mcp tool ------------------------------------------------------


def _parse_tool_result(result: Dict[str, Any]) -> Any:
    """Interpret an MCP `tools/call` result payload: prefer `structuredContent`
    (already-parsed JSON), else try to JSON-parse `content[0].text`, else fall
    back to the raw text itself."""
    if result.get("isError"):
        content = result.get("content") or []
        text = content[0].get("text") if content and isinstance(content[0], dict) else None
        return {"error": text or "dev-mcp tool call returned an error"}

    structured = result.get("structuredContent")
    if structured is not None:
        return structured

    content = result.get("content") or []
    if content and isinstance(content[0], dict):
        text = content[0].get("text")
        if isinstance(text, str):
            import json as _json
            try:
                return _json.loads(text)
            except ValueError:
                return text
    return result


def _log_dev_mcp_call(entry_name: str, tool_name: str, status_code: Optional[int], latency_ms: int) -> None:
    """Best-effort audit log row -- caller attribution is left None for
    assistant-driven dev-mcp calls (accepted v1 gap). Never lets a logging
    failure break the actual tool call."""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        db.add(models.McpAuditLog(
            entry_name=entry_name, caller=None, tool=tool_name,
            status_code=status_code, latency_ms=latency_ms,
        ))
        db.commit()
    except Exception:
        logger.warning("assistant_external_mcp: failed to write audit log for %s/%s", entry_name, tool_name,
                        exc_info=True)
    finally:
        db.close()


async def call_dev_mcp_tool(*, base_url: str, tool_name: str, **arguments: Any) -> Any:
    """Invoke a dev-mcp tool over a fresh MCP session (dev-mcp mints a new
    Gitea PAT per `initialize` anyway, so session pooling buys nothing).
    Never raises -- matches `_execute_tool`'s contract exactly, since this
    closure *is* what gets invoked as `tool.callable(**args)`.
    """
    started = time.monotonic()
    status_code: Optional[int] = None
    try:
        result = await mcp_introspect.call_tool(base_url, tool_name, arguments)
        status_code = 200
        return _parse_tool_result(result)
    except Exception as e:
        logger.warning("assistant_external_mcp: dev-mcp tool call %r failed: %s", tool_name, e)
        status_code = getattr(getattr(e, "response", None), "status_code", None)
        return {"error": str(e)}
    finally:
        latency_ms = int((time.monotonic() - started) * 1000)
        _log_dev_mcp_call(DEV_MCP_ENTRY_NAME, tool_name, status_code, latency_ms)


# --- catalog integration ---------------------------------------------------------


def build_sdlc_tools(db: Session) -> List[Any]:
    """Build one `AssistantTool` per cached dev-mcp McpTool row, or [] if
    dev-mcp isn't installed/ready.

    `AssistantTool` is imported locally (function-level, not module-level) to
    avoid a circular import: `assistant_tools.py` imports this module (also
    via a local, in-function import -- see its `_build_catalog`/
    `describe_capabilities`) to build the "sdlc" domain's tools.
    """
    from app.services.assistant_tools import AssistantTool

    install = get_dev_mcp_install(db)
    if install is None:
        return []

    base_url = mcp_introspect.resolve_target(install.service_url, _DEV_MCP_KIND)
    tools = db.query(models.McpTool).filter_by(install_id=install.id).all()

    out: List[Any] = []
    for tool in tools:
        callable_fn: Callable[..., Awaitable[Any]] = functools.partial(
            call_dev_mcp_tool, base_url=base_url, tool_name=tool.tool_name,
        )
        out.append(AssistantTool(
            name=tool.tool_name,
            description=tool.description or "",
            parameters=tool.schema_json or {"type": "object", "properties": {}},
            risk=classify_dev_mcp_tool(tool.tool_name),
            callable=callable_fn,
        ))
    return out
