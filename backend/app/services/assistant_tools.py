"""Tool catalog for the Platform Assistant.

Builds an OpenAI-style function-calling tool spec from the `mcp/` (waip-mcp)
tool catalog and classifies each tool's *risk* (read-only vs mutating) so the
orchestration loop (`assistant_service.py`) knows which calls it can execute
immediately and which need explicit human approval first. Also registers one
extra tool, `docs_search`, that isn't part of the mcp catalog at all.

FastMCP tool introspection
---------------------------
`waip_mcp.server.build()` returns the process-wide `FastMCP` instance (tool
modules are imported as a side effect, which is what actually registers
`@mcp.tool`-decorated functions). Enumerating its tools turns out to be a
real moving target: this backend's `requirements.txt` pins `fastmcp>=2.10`
(unpinned upper bound), while `mcp/uv.lock` -- the lockfile that's actually
supposed to govern what `mcp/`'s own `uv sync` installs -- currently resolves
`fastmcp==3.2.4`. Installing *both* into scratch venvs and introspecting a
live `FastMCP` instance from each (`dir()`, docstrings, actually calling the
enumeration methods) turned up a real, breaking difference between them:

- **2.13.0.2**: `await mcp_instance.get_tools()` -> `dict[str, FunctionTool]`.
  `@mcp.tool` (bare decorator) rebinds the module-level name to the
  `FunctionTool` object itself, so a decorator applied textually *above* it
  (e.g. `@endpoint(...)` in `tools/skills.py`) runs *second* (decorators
  apply bottom-up) and stamps `_endpoint` onto that `FunctionTool` --
  `tool._endpoint`, NOT `tool.fn._endpoint`.
- **3.2.4**: `get_tools()` no longer exists at all (`AttributeError`); the
  enumeration method is `await mcp_instance.list_tools()` -> `Sequence[Tool]`
  (a plain list, not name-keyed). `FunctionTool` also became a pydantic
  `BaseModel` with `extra="forbid"` here, and -- likely as a side effect --
  `@mcp.tool` now returns the *original plain function unchanged* rather than
  the `FunctionTool` wrapper. So `@endpoint(...)` stamps `_endpoint` onto the
  raw function this time: `tool.fn._endpoint`, NOT `tool._endpoint`.

Everything else needed here is stable across both: `.name`, `.description`
(from the tool function's docstring), `.parameters` (already a JSON-schema
dict -- FastMCP builds this from the type-hinted signature for the MCP
protocol itself, so there's nothing to re-derive), and `.fn` (the original
underlying async callable, safe to invoke directly with `await
tool.fn(**args)`, bypassing MCP/stdio entirely) all resolve the same way on
both versions.

Given the backend's own dependency pin doesn't guarantee which of these a
real deployment gets, `_list_tools()` and `classify_from_endpoint()` below
are written to tolerate *both* shapes rather than assuming one -- re-verified
live against both 2.13.0.2 and 3.2.4 while writing this. If a future fastmcp
release changes the enumeration API again, this is the integration point to
re-`dir()` and extend, not the tool-domain code.
"""
from __future__ import annotations

import ast
import asyncio
import inspect
import json
import logging
import re
import textwrap
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, FrozenSet, List, Optional, Tuple

from sqlalchemy.orm import Session

from app import catalog_paths, models
from app.services import assistant_tool_domains

logger = logging.getLogger(__name__)

READ_ONLY = "read_only"
MUTATING = "mutating"

DOCS_SEARCH_TOOL_NAME = "docs_search"
ASSISTANT_LIST_CAPABILITIES_TOOL_NAME = "assistant_list_capabilities"
ASSISTANT_UPDATE_OWN_SETTINGS_TOOL_NAME = "assistant_update_own_settings"

# skills_* tools are never governed by the per-domain tool_domain_overrides
# machinery below -- they're excluded from that generic pass unconditionally.
# A specific 5-tool read-only subset (_READONLY_SKILL_TOOL_NAMES, see below)
# is added back in, but only when the AssistantSkillEnablement allowlist is
# non-empty, and wrapped to enforce that allowlist at the argument/result
# level (there's no one-tool-per-skill to gate at catalog-inclusion level).
ALWAYS_EXCLUDED_TOOL_NAME_PREFIXES = ("skills_",)

# The ~5 skills_* tools that actually let a caller read a skill's content
# (list/get/versions/files/file content) -- everything else in skills_* (~20
# more: delete/upload/marketplace/instance/attach/etc.) stays admin-UI-only,
# no setting ever re-enables them.
_READONLY_SKILL_TOOL_NAMES = frozenset({
    "skills_list", "skills_get", "skills_versions", "skills_files", "skills_file_read",
})

# OpenAI's function-calling API hard-caps a single request's `tools` array at
# 128 entries -- exceeding it 400s the ENTIRE chat completion, not just the
# offending tool (verified live against the platform's own gateway: "Invalid
# 'tools': array too long. Expected an array with maximum length 128, but got
# an array with length 153 instead."). The full mcp catalog is ~152 tools, so
# "full tool parity" has to mean "everything that fits," not literally every
# tool on every request.
#
# Truncation is domain-boundary-aligned (see _build_catalog): tool domains are
# walked in TOOL_DOMAINS' declared order, and once adding a whole domain would
# exceed this budget, that domain and every domain after it is dropped in
# full, rather than alphabetically mid-domain -- so the cut has a stated
# reason and doesn't silently orphan half a domain's tools.
MAX_MCP_TOOLS = 120


@dataclass(frozen=True)
class AssistantTool:
    name: str
    description: str
    parameters: Dict[str, Any]
    risk: str  # READ_ONLY | MUTATING
    callable: Callable[..., Awaitable[Any]]

    def to_openai_spec(self) -> Dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description or "",
                "parameters": self.parameters or {"type": "object", "properties": {}},
            },
        }


# --- risk classification ---------------------------------------------------


def classify_from_endpoint(tool: Any) -> Optional[str]:
    """Primary signal: the `@endpoint(METHOD, path)` stamp -- checked on both
    `tool` and `tool.fn`, since *which* of those actually carries it depends
    on the installed fastmcp version (see module docstring)."""
    ep = getattr(tool, "_endpoint", None) or getattr(getattr(tool, "fn", None), "_endpoint", None)
    if not ep:
        return None
    method = (ep[0] or "").upper()
    return READ_ONLY if method in ("GET", "HEAD") else MUTATING


def classify_from_source(fn: Callable[..., Any]) -> str:
    """Fallback for the ~110 tools with no `@endpoint` stamp: statically parse
    the function body for its `request("<METHOD>", ...)` / `upload(...)` calls
    (every tool body is a thin wrapper around one of those two, imported from
    `..client`).

    Fail-safe by construction: `upload(...)` is always mutating; a `request()`
    call whose method literal can't be extracted, more than one distinct
    method literal in the body, or no `request`/`upload` call at all (e.g. the
    handful of `s3_*` tools that call boto3 directly) all default to MUTATING
    rather than guessing read-only.
    """
    try:
        source = textwrap.dedent(inspect.getsource(fn))
        tree = ast.parse(source)
    except (OSError, TypeError, SyntaxError):
        return MUTATING

    methods: set[str] = set()
    saw_upload = False
    unparseable_request = False

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
        if name == "upload":
            saw_upload = True
        elif name == "request":
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                methods.add(node.args[0].value.upper())
            else:
                unparseable_request = True

    if saw_upload or unparseable_request:
        return MUTATING
    if len(methods) == 1:
        method = next(iter(methods))
        return READ_ONLY if method in ("GET", "HEAD") else MUTATING
    # Zero (no request()/upload() call found at all) or >1 distinct methods.
    return MUTATING


# Tools that hand back a live, directly-usable credential even though their
# backend route is a GET -- classifying these read-only would let the model
# auto-execute them with no human approval, sending the raw secret to
# whichever LLM backs the assistant and persisting it in plaintext in
# assistant_messages. HTTP-verb-based classification can never catch this
# class of tool (a "read" of a credential is still a credential exposure),
# so it's an explicit, hand-maintained override rather than a heuristic.
# `clusters_kubeconfig` returns a full kubeconfig with the cluster's raw
# bearer token embedded -- in this platform's typical self-managed
# single-cluster deployment, that token is the backend's own cluster-admin
# ServiceAccount credential (see Installation/core/weaverai/install.sh).
CREDENTIAL_EXPOSING_TOOL_NAMES = frozenset({
    "clusters_kubeconfig",
})


def classify_tool(tool: Any) -> str:
    if getattr(tool, "name", None) in CREDENTIAL_EXPOSING_TOOL_NAMES:
        return MUTATING
    risk = classify_from_endpoint(tool)
    if risk is not None:
        return risk
    return classify_from_source(tool.fn)


# --- docs_search -------------------------------------------------------------


def _candidate_doc_files() -> List[Path]:
    """Every docs/**.md file (docs/README.md is the map).

    Degrades to an empty list (never raises) when `docs/` isn't mounted into
    this deployment at all -- see catalog_paths.get_docs_root()'s docstring.
    """
    docs_root = catalog_paths.get_docs_root()
    if docs_root is None:
        return []
    unique: List[Path] = []
    seen: set = set()
    for f in sorted(docs_root.rglob("*.md")):
        try:
            resolved = f.resolve()
        except OSError:
            continue
        if resolved not in seen:
            seen.add(resolved)
            unique.append(resolved)
    return unique


def _display_path(path: Path) -> str:
    backend_root = catalog_paths.get_app_package_root().parent
    repo_root = backend_root.parent
    for base in (repo_root, backend_root):
        try:
            return str(path.relative_to(base))
        except ValueError:
            continue
    return str(path)


def docs_search(query: str, *, max_results: int = 8) -> List[Dict[str, str]]:
    """Case-insensitive search over the docs/**.md files.

    Matches per-paragraph (blank-line-delimited chunks): either the whole
    query appears as a substring, or every whitespace-separated keyword in it
    does. Intentionally simple (no ranking/stemming) per the step-2 spec --
    good enough for an admin assistant to locate the right doc, not a search
    engine.
    """
    q = (query or "").strip()
    if not q:
        return []

    files = _candidate_doc_files()
    if not files:
        return [{
            "path": "",
            "snippet": "Documentation index unavailable in this environment "
                       "(docs/ is not mounted into this deployment).",
        }]

    q_lower = q.lower()
    keywords = [w for w in q_lower.split() if w]
    results: List[Dict[str, str]] = []

    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for para in re.split(r"\n\s*\n", text):
            para_lower = para.lower()
            if q_lower in para_lower or (keywords and all(k in para_lower for k in keywords)):
                snippet = " ".join(para.split())[:400]
                if not snippet:
                    continue
                results.append({"path": _display_path(path), "snippet": snippet})
                if len(results) >= max_results:
                    return results
    return results


async def _docs_search_tool(query: str) -> List[Dict[str, str]]:
    return docs_search(query)


# --- shared settings helpers --------------------------------------------------


def get_or_create_settings(db: Session) -> models.AssistantSettings:
    """Shared by app/api/assistant.py and the catalog builder below -- there's
    exactly one (singleton-ish) AssistantSettings row."""
    row = db.query(models.AssistantSettings).first()
    if row is None:
        row = models.AssistantSettings()
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def load_bool_map(raw: Optional[str]) -> Dict[str, bool]:
    """Parse a sparse {key: bool} JSON blob (tool_domain_overrides_json /
    tool_overrides_json). Never raises -- a corrupt/foreign value degrades to
    "no overrides" rather than 500ing every catalog build."""
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): bool(v) for k, v in data.items()}


def resolve_domain_enabled(
    domain: assistant_tool_domains.ToolDomain, tool_domain_overrides: Dict[str, bool],
    settings_row: models.AssistantSettings,
) -> bool:
    """mcp_store predates the domain-map design and keeps its own dedicated
    column -- an explicit "mcp_store" key in tool_domain_overrides still wins
    (so the full-replace settings PUT / meta-tool can address it uniformly),
    falling back to the dedicated column rather than the domain's
    default_enabled when absent.
    """
    if domain.key == "mcp_store":
        return tool_domain_overrides.get("mcp_store", settings_row.mcp_store_enabled)
    return tool_domain_overrides.get(domain.key, domain.default_enabled)


# --- skills allowlist enforcement ----------------------------------------------


def _wrap_skill_tool(tool_name: str, fn: Callable[..., Awaitable[Any]], allowed: FrozenSet[str]):
    """Enforce the AssistantSkillEnablement allowlist at the argument/result
    level -- skills_* tools take a skill name as an argument rather than being
    one-tool-per-skill, so there's no catalog-inclusion toggle that could gate
    this. Never raises, matching _execute_tool's never-raise contract.
    """
    async def wrapped(**kwargs: Any) -> Any:
        if tool_name == "skills_list":
            result = await fn(**kwargs)
            if isinstance(result, list):
                return [row for row in result if isinstance(row, dict) and row.get("name") in allowed]
            return result
        skill_name = kwargs.get("name")
        if skill_name not in allowed:
            return {
                "error": f"Skill '{skill_name}' is not enabled for the assistant. "
                         "An admin can enable it in Assistant Settings.",
            }
        return await fn(**kwargs)

    return wrapped


# --- meta-tools: conversational self-configuration -----------------------------


async def _assistant_list_capabilities_tool() -> Dict[str, Any]:
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        return await describe_capabilities(db)
    finally:
        db.close()


def _apply_own_settings_update(
    db: Session,
    enable_domains: Optional[List[str]],
    disable_domains: Optional[List[str]],
    enable_tools: Optional[List[str]],
    disable_tools: Optional[List[str]],
    enable_skills: Optional[List[str]],
    disable_skills: Optional[List[str]],
) -> Dict[str, Any]:
    settings_row = get_or_create_settings(db)
    tool_domain_overrides = load_bool_map(settings_row.tool_domain_overrides_json)
    tool_overrides = load_bool_map(settings_row.tool_overrides_json)

    valid_domain_keys = {d.key for d in assistant_tool_domains.TOOL_DOMAINS}
    skipped_unknown: List[str] = []
    applied: Dict[str, List[str]] = {
        "enabled_domains": [], "disabled_domains": [],
        "enabled_tools": [], "disabled_tools": [],
        "enabled_skills": [], "disabled_skills": [],
    }

    def _set_domain(key: str, value: bool, bucket: str) -> None:
        if key not in valid_domain_keys:
            skipped_unknown.append(key)
            return
        if key == "mcp_store":
            settings_row.mcp_store_enabled = value
            tool_domain_overrides.pop("mcp_store", None)
        else:
            tool_domain_overrides[key] = value
        applied[bucket].append(key)

    for key in enable_domains or []:
        _set_domain(key, True, "enabled_domains")
    for key in disable_domains or []:
        _set_domain(key, False, "disabled_domains")

    for name in enable_tools or []:
        tool_overrides[name] = True
        applied["enabled_tools"].append(name)
    for name in disable_tools or []:
        tool_overrides[name] = False
        applied["disabled_tools"].append(name)

    known_skill_names = {row[0] for row in db.query(models.SkillEntry.name).distinct().all()}
    existing_allowed = {
        row.skill_name for row in db.query(models.AssistantSkillEnablement).all()
    }

    for name in enable_skills or []:
        if name not in known_skill_names:
            skipped_unknown.append(name)
            continue
        if name not in existing_allowed:
            db.add(models.AssistantSkillEnablement(skill_name=name, enabled_by="assistant"))
            existing_allowed.add(name)
        applied["enabled_skills"].append(name)

    for name in disable_skills or []:
        if name not in known_skill_names:
            skipped_unknown.append(name)
            continue
        row_to_delete = (
            db.query(models.AssistantSkillEnablement)
            .filter(models.AssistantSkillEnablement.skill_name == name)
            .first()
        )
        if row_to_delete is not None:
            db.delete(row_to_delete)
            existing_allowed.discard(name)
        applied["disabled_skills"].append(name)

    settings_row.tool_domain_overrides_json = json.dumps(tool_domain_overrides) if tool_domain_overrides else None
    settings_row.tool_overrides_json = json.dumps(tool_overrides) if tool_overrides else None
    settings_row.catalog_version = (settings_row.catalog_version or 0) + 1
    db.commit()

    return {"applied": applied, "skipped_unknown": skipped_unknown}


async def _assistant_update_own_settings_tool(
    enable_domains: Optional[List[str]] = None,
    disable_domains: Optional[List[str]] = None,
    enable_tools: Optional[List[str]] = None,
    disable_tools: Optional[List[str]] = None,
    enable_skills: Optional[List[str]] = None,
    disable_skills: Optional[List[str]] = None,
) -> Dict[str, Any]:
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        return _apply_own_settings_update(
            db, enable_domains, disable_domains, enable_tools, disable_tools, enable_skills, disable_skills,
        )
    finally:
        db.close()


# --- capability listing (backs GET /api/assistant/tool-catalog, GET /skills,
# and the assistant_list_capabilities meta-tool) --------------------------------


async def describe_capabilities(db: Session) -> Dict[str, Any]:
    """Enumerate every real mcp tool (grouped by domain, "everything that
    could be enabled") cross-referenced with the admin's actual current
    settings for each domain's resolved `enabled` state, plus the current
    skill allowlist. Shared by the router's GET /tool-catalog +GET /skills
    handlers and the assistant_list_capabilities meta-tool -- the model has no
    other way to discover valid domain/skill keys to pass to
    assistant_update_own_settings.
    """
    import waip_mcp.server as waip_server

    settings_row = get_or_create_settings(db)
    tool_domain_overrides = load_bool_map(settings_row.tool_domain_overrides_json)

    mcp_instance = waip_server.build()
    mcp_tools = await _list_mcp_tools(mcp_instance)

    by_domain: Dict[str, List[str]] = {}
    for tool in mcp_tools:
        name = tool.name
        if name.startswith(ALWAYS_EXCLUDED_TOOL_NAME_PREFIXES):
            continue
        domain = assistant_tool_domains.domain_for_tool_name(name)
        if domain is None:
            continue
        by_domain.setdefault(domain.key, []).append(name)

    from app.services import assistant_external_mcp

    dev_mcp_tools = assistant_external_mcp.list_dev_mcp_tools(db)
    if dev_mcp_tools:
        by_domain[assistant_external_mcp.SDLC_DOMAIN_KEY] = sorted(t.tool_name for t in dev_mcp_tools)

    catalog_result = await _get_catalog_result(db)

    domains = []
    for domain in assistant_tool_domains.TOOL_DOMAINS:
        names = sorted(by_domain.get(domain.key, []))
        domains.append({
            "key": domain.key,
            "label": domain.label,
            "description": domain.description,
            "default_enabled": domain.default_enabled,
            "enabled": resolve_domain_enabled(domain, tool_domain_overrides, settings_row),
            "tool_names": names,
            "tool_count": len(names),
        })

    skill_rows = db.query(models.AssistantSkillEnablement).all()
    allowed_skill_names = sorted(row.skill_name for row in skill_rows)

    always_on_tools = sorted([
        DOCS_SEARCH_TOOL_NAME, ASSISTANT_LIST_CAPABILITIES_TOOL_NAME, ASSISTANT_UPDATE_OWN_SETTINGS_TOOL_NAME,
    ])

    return {
        "domains": domains,
        "always_on_tools": always_on_tools,
        "total_tool_count": len(mcp_tools),
        "included_tool_count": catalog_result.included_mcp_tools,
        "max_tools": MAX_MCP_TOOLS,
        "truncated": bool(catalog_result.dropped_domain_keys),
        "dropped_domain_keys": catalog_result.dropped_domain_keys,
        "allowed_skills": allowed_skill_names,
    }


# --- catalog build + cache ---------------------------------------------------


@dataclass(frozen=True)
class CatalogBuildResult:
    tools: Dict[str, AssistantTool]
    dropped_domain_keys: List[str] = field(default_factory=list)
    total_mcp_tools: int = 0
    included_mcp_tools: int = 0


_catalog_cache: Optional[Tuple[int, CatalogBuildResult]] = None
_catalog_lock = threading.Lock()


async def _list_mcp_tools(mcp_instance: Any) -> List[Any]:
    """Enumerate a FastMCP instance's registered tools across the two
    incompatible APIs seen in the wild (see module docstring): fastmcp<3's
    `get_tools() -> dict[str, Tool]`, and fastmcp>=3's `list_tools() ->
    Sequence[Tool]`. Prefers whichever is actually present rather than
    branching on a version string.
    """
    get_tools = getattr(mcp_instance, "get_tools", None)
    if get_tools is not None:
        result = await get_tools()
        return list(result.values()) if isinstance(result, dict) else list(result)

    list_tools = getattr(mcp_instance, "list_tools", None)
    if list_tools is not None:
        result = await list_tools()
        return list(result.values()) if isinstance(result, dict) else list(result)

    raise RuntimeError(
        "assistant_tools: installed fastmcp exposes neither get_tools() nor "
        "list_tools() on FastMCP -- this integration point needs updating "
        "for the installed fastmcp version."
    )


async def _build_catalog(db: Session) -> CatalogBuildResult:
    import waip_mcp.server as waip_server

    settings_row = get_or_create_settings(db)
    tool_domain_overrides = load_bool_map(settings_row.tool_domain_overrides_json)
    tool_overrides = load_bool_map(settings_row.tool_overrides_json)

    mcp_instance = waip_server.build()
    mcp_tools = await _list_mcp_tools(mcp_instance)

    # Bucket enabled tools by domain key ("_none" for tools matching no
    # registered domain -- fail open to "always enabled," matching today's
    # implicit "everything not excluded is on" behavior).
    domain_buckets: Dict[str, List[AssistantTool]] = {}
    skills_raw: Dict[str, Any] = {}
    excluded_skills = 0
    skipped_disabled = 0
    read_only_count = 0

    for tool in mcp_tools:
        name = tool.name
        if name.startswith(ALWAYS_EXCLUDED_TOOL_NAME_PREFIXES):
            excluded_skills += 1
            if name in _READONLY_SKILL_TOOL_NAMES:
                skills_raw[name] = tool
            continue

        domain = assistant_tool_domains.domain_for_tool_name(name)
        domain_enabled = resolve_domain_enabled(domain, tool_domain_overrides, settings_row) if domain else True
        tool_enabled = tool_overrides.get(name, domain_enabled)
        if not tool_enabled:
            skipped_disabled += 1
            continue

        risk = classify_tool(tool)
        if risk == READ_ONLY:
            read_only_count += 1
        assistant_tool = AssistantTool(
            name=name,
            description=tool.description or "",
            parameters=tool.parameters or {"type": "object", "properties": {}},
            risk=risk,
            callable=tool.fn,
        )
        bucket_key = domain.key if domain else "_none"
        domain_buckets.setdefault(bucket_key, []).append(assistant_tool)

    # Domain-boundary-aligned truncation: walk domains in declared order
    # (with the "_none" bucket first, since those tools have no toggle and
    # must never be silently dropped), and once adding a whole domain would
    # exceed the budget, drop that domain and every domain after it in full.
    catalog: Dict[str, AssistantTool] = {}
    dropped_domain_keys: List[str] = []
    count = 0
    ordered_keys = ["_none"] + [d.key for d in assistant_tool_domains.TOOL_DOMAINS]
    for i, key in enumerate(ordered_keys):
        bucket = domain_buckets.get(key)
        if not bucket:
            continue
        if key != "_none" and count + len(bucket) > MAX_MCP_TOOLS:
            dropped_domain_keys.extend(k for k in ordered_keys[i:] if domain_buckets.get(k))
            logger.warning(
                "assistant_tools: catalog would exceed the %d-tool safety budget (OpenAI's "
                "function-calling API hard-caps at 128 total) -- dropping domain(s) %s in full",
                MAX_MCP_TOOLS, dropped_domain_keys,
            )
            break
        for t in bucket:
            catalog[t.name] = t
        count += len(bucket)

    included_mcp_tools = len(catalog)
    total_mcp_tools = len(mcp_tools)

    catalog[DOCS_SEARCH_TOOL_NAME] = AssistantTool(
        name=DOCS_SEARCH_TOOL_NAME,
        description=(
            "Search the platform's own documentation (the docs/ tree) "
            "for a query. Read-only. Use this before answering questions about how a "
            "platform feature works, rather than guessing."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Case-insensitive substring/keyword(s) to search for.",
                },
            },
            "required": ["query"],
        },
        risk=READ_ONLY,
        callable=_docs_search_tool,
    )

    catalog[ASSISTANT_LIST_CAPABILITIES_TOOL_NAME] = AssistantTool(
        name=ASSISTANT_LIST_CAPABILITIES_TOOL_NAME,
        description=(
            "List the Platform Assistant's own current capabilities: which tool domains are "
            "enabled/disabled (with their tool names/counts), and which Agent Skills are "
            "allowlisted for it. Read-only, no arguments. Call this before "
            "assistant_update_own_settings, since it's the only way to discover valid "
            "domain/skill keys."
        ),
        parameters={"type": "object", "properties": {}},
        risk=READ_ONLY,
        callable=_assistant_list_capabilities_tool,
    )

    catalog[ASSISTANT_UPDATE_OWN_SETTINGS_TOOL_NAME] = AssistantTool(
        name=ASSISTANT_UPDATE_OWN_SETTINGS_TOOL_NAME,
        description=(
            "Change the Platform Assistant's own capabilities: enable/disable tool domains "
            "or individual tools, and enable/disable Agent Skills it may read. This is a "
            "mutating action and always pauses for admin approval first. Deltas are merged "
            "into the existing configuration, not a full replace -- only pass the "
            "domains/tools/skills you actually want to change. Unknown domain/skill/tool "
            "names are silently skipped and reported back rather than failing the whole call."
        ),
        parameters={
            "type": "object",
            "properties": {
                "enable_domains": {"type": "array", "items": {"type": "string"}},
                "disable_domains": {"type": "array", "items": {"type": "string"}},
                "enable_tools": {"type": "array", "items": {"type": "string"}},
                "disable_tools": {"type": "array", "items": {"type": "string"}},
                "enable_skills": {"type": "array", "items": {"type": "string"}},
                "disable_skills": {"type": "array", "items": {"type": "string"}},
            },
        },
        risk=MUTATING,
        callable=_assistant_update_own_settings_tool,
    )

    # Skills allowlist: only present at all when at least one skill is
    # allowlisted (matches today's "skills_* fully excluded" behavior when
    # AssistantSkillEnablement is empty).
    allowed_skill_names = frozenset(
        row.skill_name for row in db.query(models.AssistantSkillEnablement).all()
    )
    if allowed_skill_names:
        for name in _READONLY_SKILL_TOOL_NAMES:
            raw_tool = skills_raw.get(name)
            if raw_tool is None:
                continue
            catalog[name] = AssistantTool(
                name=name,
                description=raw_tool.description or "",
                parameters=raw_tool.parameters or {"type": "object", "properties": {}},
                risk=READ_ONLY,
                callable=_wrap_skill_tool(name, raw_tool.fn, allowed_skill_names),
            )

    allowlisted_skill_tool_count = len(_READONLY_SKILL_TOOL_NAMES) if allowed_skill_names else 0
    logger.info(
        "assistant_tools: built catalog of %d mcp tools (%d read-only, %d mutating) out of "
        "%d discovered (%d skills_* excluded, %d disabled by settings), +docs_search "
        "+assistant_list_capabilities +assistant_update_own_settings +%d allowlisted skill tools",
        included_mcp_tools, read_only_count, included_mcp_tools - read_only_count,
        total_mcp_tools, excluded_skills, skipped_disabled, allowlisted_skill_tool_count,
    )
    return CatalogBuildResult(
        tools=catalog, dropped_domain_keys=dropped_domain_keys,
        total_mcp_tools=total_mcp_tools, included_mcp_tools=included_mcp_tools,
    )


async def _get_catalog_result(db: Session) -> CatalogBuildResult:
    """Version-aware cache: rebuild only when AssistantSettings.catalog_version
    differs from what's cached, so every settings/skills/meta-tool mutation
    (each of which bumps catalog_version in the same commit) is picked up on
    the very next call with no explicit invalidation call needed. Correct
    across this app's multiple uvicorn workers -- each worker independently
    re-reads the row -- with no cross-process pub/sub required.
    """
    global _catalog_cache
    settings_row = get_or_create_settings(db)
    version = settings_row.catalog_version
    if _catalog_cache is not None and _catalog_cache[0] == version:
        return _catalog_cache[1]
    with _catalog_lock:
        if _catalog_cache is None or _catalog_cache[0] != version:
            result = await _build_catalog(db)
            _catalog_cache = (version, result)
    return _catalog_cache[1]


async def get_catalog(db: Session) -> Dict[str, AssistantTool]:
    """Return the cached tool catalog, building/rebuilding it as needed."""
    result = await _get_catalog_result(db)
    return result.tools


async def get_tool_specs(db: Session) -> List[Dict[str, Any]]:
    catalog = await get_catalog(db)
    return [tool.to_openai_spec() for tool in catalog.values()]


def reset_catalog_cache() -> None:
    """Test-only: drop the cached catalog so the next get_catalog() rebuilds it."""
    global _catalog_cache
    with _catalog_lock:
        _catalog_cache = None


async def _run_sync() -> None:
    # Small manual smoke-test entry point -- `python -m app.services.assistant_tools`
    # prints the classified catalog once, for eyeballing after a fastmcp/tool-catalog
    # change. Not used by the app itself.
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        catalog = await get_catalog(db)
    finally:
        db.close()
    for name in sorted(catalog):
        tool = catalog[name]
        print(f"{tool.risk:10s} {name}")


if __name__ == "__main__":
    asyncio.run(_run_sync())
