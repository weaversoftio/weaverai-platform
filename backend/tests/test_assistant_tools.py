"""Risk-classification tests for the Platform Assistant's tool catalog.

`classify_from_endpoint`/`classify_from_source` are pure functions tested here
against synthetic fixtures (no need to touch the real fastmcp catalog for the
fail-safe/edge-case behavior), plus integration checks that build the real
mcp/ catalog -- this is the "print the full classified list and skim it for
anything obviously wrong" step-2 spec asked for, kept as a real, repeatable
test rather than a throwaway script -- and the newer tool-domain/override/
skills-allowlist/truncation/cache-versioning behavior added alongside admin-
configurable capabilities (see app/services/assistant_tool_domains.py).
"""
import linecache

import pytest

from app import models
from app.services import assistant_tool_domains, assistant_tools


class _FakeTool:
    """Stand-in for a fastmcp `FunctionTool` -- only the attributes
    `classify_tool` actually reads."""

    def __init__(self, fn, endpoint=None):
        self.fn = fn
        if endpoint is not None:
            self._endpoint = endpoint


_source_counter = 0


def _make(source: str, name: str = "fn"):
    """Compile `source` and return `ns[name]`, with `inspect.getsource` made to
    work on the result via a fake linecache entry -- `classify_from_source`
    relies on `inspect.getsource`, which needs a real file OR a linecache
    entry to find a function's text back from its code object.
    """
    global _source_counter
    _source_counter += 1
    filename = f"<assistant_tools_test_{_source_counter}>"
    lines = source.splitlines(keepends=True)
    linecache.cache[filename] = (len(source), None, lines, filename)
    ns: dict = {}
    exec(compile(source, filename, "exec"), ns)  # noqa: S102 - test fixture only
    return ns[name]


# --- classify_from_endpoint ---------------------------------------------------


def test_endpoint_get_is_read_only():
    tool = _FakeTool(fn=lambda: None, endpoint=("GET", "/api/x"))
    assert assistant_tools.classify_from_endpoint(tool) == assistant_tools.READ_ONLY


def test_endpoint_head_is_read_only():
    tool = _FakeTool(fn=lambda: None, endpoint=("HEAD", "/api/x"))
    assert assistant_tools.classify_from_endpoint(tool) == assistant_tools.READ_ONLY


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
def test_endpoint_mutating_methods(method):
    tool = _FakeTool(fn=lambda: None, endpoint=(method, "/api/x"))
    assert assistant_tools.classify_from_endpoint(tool) == assistant_tools.MUTATING


def test_endpoint_absent_returns_none():
    tool = _FakeTool(fn=lambda: None)
    assert assistant_tools.classify_from_endpoint(tool) is None


# --- classify_from_source (fallback path) -------------------------------------


def test_source_single_get_is_read_only():
    fn = _make(
        "async def fn():\n"
        "    return await request('GET', '/api/things')\n"
    )
    assert assistant_tools.classify_from_source(fn) == assistant_tools.READ_ONLY


def test_source_single_post_is_mutating():
    fn = _make(
        "async def fn():\n"
        "    return await request('POST', '/api/things', json={})\n"
    )
    assert assistant_tools.classify_from_source(fn) == assistant_tools.MUTATING


def test_source_single_delete_is_mutating():
    fn = _make(
        "async def fn():\n"
        "    return await request('DELETE', '/api/things/1')\n"
    )
    assert assistant_tools.classify_from_source(fn) == assistant_tools.MUTATING


def test_source_upload_is_always_mutating():
    fn = _make(
        "async def fn():\n"
        "    return await upload('/api/things', '/tmp/f')\n"
    )
    assert assistant_tools.classify_from_source(fn) == assistant_tools.MUTATING


def test_source_no_request_call_defaults_mutating():
    """Fail-safe: a tool body that never calls request()/upload() at all
    (e.g. the s3_* tools that talk to boto3 directly) must never be silently
    treated as safe to auto-run."""
    fn = _make(
        "async def fn():\n"
        "    return 42\n"
    )
    assert assistant_tools.classify_from_source(fn) == assistant_tools.MUTATING


def test_source_multiple_distinct_methods_defaults_mutating():
    """Fail-safe: ambiguous (more than one distinct HTTP method) -> mutating."""
    fn = _make(
        "async def fn(create: bool):\n"
        "    if create:\n"
        "        return await request('POST', '/api/things')\n"
        "    return await request('GET', '/api/things')\n"
    )
    assert assistant_tools.classify_from_source(fn) == assistant_tools.MUTATING


def test_source_dynamic_method_defaults_mutating():
    """Fail-safe: a non-literal method argument can't be classified -> mutating."""
    fn = _make(
        "async def fn(method):\n"
        "    return await request(method, '/api/things')\n"
    )
    assert assistant_tools.classify_from_source(fn) == assistant_tools.MUTATING


def test_classify_tool_prefers_endpoint_over_source():
    # Source alone would say GET -> read_only; the @endpoint stamp says POST -> mutating.
    # The stamp must win (it's the primary signal).
    fn = _make(
        "async def fn():\n"
        "    return await request('GET', '/api/things')\n"
    )
    tool = _FakeTool(fn=fn, endpoint=("POST", "/api/things"))
    assert assistant_tools.classify_tool(tool) == assistant_tools.MUTATING


# --- integration: the real mcp/ catalog --------------------------------------


@pytest.mark.asyncio
async def test_build_catalog_classifies_known_tools_as_expected(db):
    catalog = await assistant_tools.get_catalog(db)

    # A representative sample across both classification paths (endpoint-stamped
    # and source-inferred), covering read-only and mutating tools.
    expected_read_only = [
        "clusters_list", "clusters_current", "components_list", "components_status",
        "inference_list", "inference_status",
        "gpu_operator_status", "installations_status",
    ]
    expected_mutating = [
        "clusters_create", "clusters_delete", "components_install", "components_uninstall",
        "inference_deploy", "inference_delete", "management_component_delete",
        "registry_creds_delete", "apps_bundle_apply",
    ]

    for name in expected_read_only:
        assert name in catalog, f"expected mcp tool {name!r} to exist in the catalog"
        assert catalog[name].risk == assistant_tools.READ_ONLY, f"{name} should be read_only"

    for name in expected_mutating:
        assert name in catalog, f"expected mcp tool {name!r} to exist in the catalog"
        assert catalog[name].risk == assistant_tools.MUTATING, f"{name} should be mutating"


@pytest.mark.asyncio
async def test_n8n_tools_classify_by_http_method_with_zero_special_casing():
    """n8n_* tools have no `@endpoint` stamp, so this exercises the same
    source-inferred fallback path as the rest of the mcp/ catalog (see
    `classify_from_source`). Deliberately reads the real fastmcp catalog
    directly (bypassing `get_catalog`/`_build_catalog`'s domain-boundary
    truncation and the `n8n` domain's `default_enabled=False`) so
    classification is asserted independent of whether the domain happens to
    be enabled or would fit under `MAX_MCP_TOOLS` for a given admin's
    settings -- a capacity/opt-in concern orthogonal to whether
    classification itself is correct, which is what this test asserts."""
    import waip_mcp.server as waip_server

    mcp_instance = waip_server.build()
    tools = {t.name: t for t in await assistant_tools._list_mcp_tools(mcp_instance)}

    expected_read_only = ["n8n_instances_list", "n8n_workflows_list", "n8n_workflow_get",
                           "n8n_executions_list", "n8n_execution_get"]
    expected_mutating = ["n8n_instance_upsert", "n8n_workflow_create", "n8n_workflow_update",
                          "n8n_workflow_delete", "n8n_workflow_activate", "n8n_workflow_deactivate",
                          "n8n_execution_delete"]

    for name in expected_read_only:
        assert name in tools, f"expected mcp tool {name!r} to exist"
        assert assistant_tools.classify_tool(tools[name]) == assistant_tools.READ_ONLY, f"{name} should be read_only"

    for name in expected_mutating:
        assert name in tools, f"expected mcp tool {name!r} to exist"
        assert assistant_tools.classify_tool(tools[name]) == assistant_tools.MUTATING, f"{name} should be mutating"


@pytest.mark.asyncio
async def test_catalog_stays_under_openai_tool_limit(db):
    """Regression: OpenAI's function-calling API hard-caps a single request's
    `tools` array at 128 entries and 400s the WHOLE chat completion if it's
    exceeded -- and that 400's plain-JSON error body doesn't look like an SSE
    `data:` line, so it silently produced an empty, invisible assistant
    reply with no error anywhere. The full mcp/ catalog is ~152 tools, so
    get_tool_specs() (what actually gets sent on the wire, docs_search
    included) must stay comfortably under 128."""
    specs = await assistant_tools.get_tool_specs(db)
    assert len(specs) < 128, f"tool catalog has {len(specs)} entries -- exceeds OpenAI's 128-tool limit"


@pytest.mark.asyncio
async def test_skills_are_always_excluded_by_default(db):
    catalog = await assistant_tools.get_catalog(db)
    leaked = [name for name in catalog if name.startswith(assistant_tools.ALWAYS_EXCLUDED_TOOL_NAME_PREFIXES)]
    assert leaked == []


@pytest.mark.asyncio
async def test_mcp_store_excluded_by_default_matching_pre_feature_behavior(db):
    """mcp_store's domain default_enabled=False (plus AssistantSettings.mcp_store_enabled
    defaulting False) reproduces the old hardcoded EXCLUDED_TOOL_NAME_PREFIXES
    exclusion -- zero behavior change on upgrade."""
    catalog = await assistant_tools.get_catalog(db)
    leaked = [name for name in catalog if name.startswith("mcp_store_")]
    assert leaked == []


@pytest.mark.asyncio
async def test_credential_exposing_tool_is_forced_mutating(db):
    """clusters_kubeconfig proxies a GET but returns a live, usable cluster
    credential -- it must require human approval like any mutating tool,
    never auto-execute just because its HTTP verb is read-only."""
    catalog = await assistant_tools.get_catalog(db)
    assert "clusters_kubeconfig" in catalog
    assert catalog["clusters_kubeconfig"].risk == assistant_tools.MUTATING


@pytest.mark.asyncio
async def test_no_destructively_named_tool_is_classified_read_only(db):
    """Sanity net matching the step-2 spec's red-flag check: nothing named like
    a delete/uninstall/remove/stop/restart/rollout op should ever come out
    read-only."""
    import re

    catalog = await assistant_tools.get_catalog(db)
    pattern = re.compile(r"(delete|uninstall|remove|destroy|revoke|cancel|stop|restart|rollout)", re.I)
    offenders = [
        name for name, tool in catalog.items()
        if tool.risk == assistant_tools.READ_ONLY and pattern.search(name)
    ]
    assert offenders == []


@pytest.mark.asyncio
async def test_docs_search_tool_is_read_only_and_present(db):
    catalog = await assistant_tools.get_catalog(db)
    tool = catalog[assistant_tools.DOCS_SEARCH_TOOL_NAME]
    assert tool.risk == assistant_tools.READ_ONLY
    spec = tool.to_openai_spec()
    assert spec["type"] == "function"
    assert spec["function"]["name"] == "docs_search"


@pytest.mark.asyncio
async def test_get_catalog_is_cached_until_version_changes(db):
    first = await assistant_tools.get_catalog(db)
    second = await assistant_tools.get_catalog(db)
    assert first is second
    assert "clusters_list" in second

    # Mutate settings and bump catalog_version, exactly like a settings PUT /
    # skills PUT / meta-tool call would -- the next get_catalog(db) call must
    # reflect it without any manual reset_catalog_cache() call.
    settings_row = assistant_tools.get_or_create_settings(db)
    settings_row.tool_domain_overrides_json = '{"clusters": false}'
    settings_row.catalog_version = (settings_row.catalog_version or 0) + 1
    db.commit()

    third = await assistant_tools.get_catalog(db)
    assert third is not second
    assert "clusters_list" not in third


def test_docs_search_returns_unavailable_message_when_root_missing(monkeypatch):
    monkeypatch.setattr(assistant_tools, "_candidate_doc_files", lambda: [])
    results = assistant_tools.docs_search("anything")
    assert len(results) == 1
    assert "unavailable" in results[0]["snippet"]


def test_docs_search_finds_a_real_doc(tmp_path, monkeypatch):
    doc = tmp_path / "example.md"
    doc.write_text("# Title\n\nThis paragraph mentions the unique-token-xyz keyword.\n")
    monkeypatch.setattr(assistant_tools, "_candidate_doc_files", lambda: [doc])
    results = assistant_tools.docs_search("unique-token-xyz")
    assert len(results) == 1
    assert "unique-token-xyz" in results[0]["snippet"]


# --- tool domain registry -----------------------------------------------------


# One real, currently-existing tool name per domain, used both for the
# per-domain resolution assertions below and the registry-completeness check.
_SAMPLE_TOOL_NAME_BY_DOMAIN = {
    "clusters": "clusters_list",
    "components": "components_list",
    "inference": "inference_list",
    "installations": "installations_status",
    "management": "management_roles_list",
    "s3": "s3_buckets_list",
    "gpu_operator": "gpu_operator_status",
    "huggingface": "hf_models_list",
    "registry_creds": "registry_creds_list",
    "service_tokens": "service_token_create",
    "common_bs": "common_bs_services",
    "apps_bundle": "apps_bundle_preview",
    "auth": "auth_login",
    "mcp_store": "mcp_store_list",
    "cluster_monitoring": "cluster_monitoring_status",
    "security_audit": "security_audit_status",
    "n8n": "n8n_workflows_list",
}


@pytest.mark.parametrize("domain_key,tool_name", sorted(_SAMPLE_TOOL_NAME_BY_DOMAIN.items()))
def test_domain_for_tool_name_resolves_every_domain(domain_key, tool_name):
    domain = assistant_tool_domains.domain_for_tool_name(tool_name)
    assert domain is not None, f"{tool_name!r} should resolve to a domain"
    assert domain.key == domain_key


def test_domain_for_tool_name_service_tokens_matches_plural_and_singular():
    # service_tokens.py mixes service_token_create/service_token_revoke
    # (singular) with service_tokens_list (plural) -- all three must resolve
    # to the same "service_tokens" domain via the shared "service_token" prefix.
    for name in ("service_token_create", "service_token_revoke", "service_tokens_list"):
        domain = assistant_tool_domains.domain_for_tool_name(name)
        assert domain is not None and domain.key == "service_tokens", name


def test_domain_for_tool_name_common_bs_matches_gateway_prefix_too():
    for name in ("common_bs_services", "common_bs_auto_install_all", "gateway_services"):
        domain = assistant_tool_domains.domain_for_tool_name(name)
        assert domain is not None and domain.key == "common_bs", name


def test_domain_for_tool_name_no_match_returns_none():
    domain = assistant_tool_domains.domain_for_tool_name("totally_unregistered_tool")
    assert domain is None


def test_domain_for_tool_name_skills_is_not_a_domain():
    """skills_* is governed by the separate per-skill allowlist, not a
    toggleable domain -- it must never resolve here."""
    assert assistant_tool_domains.domain_for_tool_name("skills_list") is None


@pytest.mark.asyncio
async def test_registry_completeness_every_real_tool_matches_a_domain(db):
    """CI safety net: every real (non-skills_*) tool name in a live-built mcp
    catalog must match some TOOL_DOMAINS prefix. If this fails after adding a
    new mcp/tools/*.py module, add the missing domain -- don't weaken or
    delete this test.
    """
    import waip_mcp.server as waip_server

    mcp_instance = waip_server.build()
    mcp_tools = await assistant_tools._list_mcp_tools(mcp_instance)

    unmatched = [
        tool.name for tool in mcp_tools
        if not tool.name.startswith("skills_") and assistant_tool_domains.domain_for_tool_name(tool.name) is None
    ]
    assert unmatched == [], f"tool name(s) with no matching domain: {unmatched}"


# --- domain / tool override resolution -----------------------------------------


async def _catalog_with_settings(db, **settings_fields):
    row = assistant_tools.get_or_create_settings(db)
    for key, value in settings_fields.items():
        setattr(row, key, value)
    db.commit()
    assistant_tools.reset_catalog_cache()
    return await assistant_tools.get_catalog(db)


@pytest.mark.asyncio
async def test_domain_absent_from_overrides_uses_default_enabled(db):
    # clusters has default_enabled=True and no override -> its tools are in.
    catalog = await _catalog_with_settings(db)
    assert "clusters_list" in catalog
    # mcp_store has default_enabled=False and no override/column set -> out.
    assert "mcp_store_list" not in catalog


@pytest.mark.asyncio
async def test_domain_override_false_disables_a_normally_on_domain(db):
    catalog = await _catalog_with_settings(db, tool_domain_overrides_json='{"clusters": false}')
    assert "clusters_list" not in catalog
    assert "clusters_create" not in catalog
    # Unrelated domains unaffected.
    assert "components_list" in catalog


@pytest.mark.asyncio
async def test_domain_override_true_via_map_enables_mcp_store(db, monkeypatch):
    # The real full catalog (~127 non-skills_* tools) plus mcp_store's ~15
    # tools would themselves hit MAX_MCP_TOOLS's truncation -- raise the
    # budget so this test isolates "does enabling the domain work" from
    # "does the overflow budget still cut it," which is covered separately.
    monkeypatch.setattr(assistant_tools, "MAX_MCP_TOOLS", 500)
    catalog = await _catalog_with_settings(db, tool_domain_overrides_json='{"mcp_store": true}')
    assert "mcp_store_list" in catalog


@pytest.mark.asyncio
async def test_mcp_store_enabled_column_also_turns_the_domain_on(db, monkeypatch):
    monkeypatch.setattr(assistant_tools, "MAX_MCP_TOOLS", 500)
    catalog = await _catalog_with_settings(db, mcp_store_enabled=True)
    assert "mcp_store_list" in catalog


@pytest.mark.asyncio
async def test_domain_map_key_wins_over_mcp_store_enabled_column(db):
    catalog = await _catalog_with_settings(
        db, mcp_store_enabled=True, tool_domain_overrides_json='{"mcp_store": false}',
    )
    assert "mcp_store_list" not in catalog


@pytest.mark.asyncio
async def test_tool_override_true_wins_over_disabled_domain(db):
    catalog = await _catalog_with_settings(
        db,
        tool_domain_overrides_json='{"clusters": false}',
        tool_overrides_json='{"clusters_list": true}',
    )
    assert "clusters_list" in catalog
    assert "clusters_create" not in catalog  # rest of the domain still off


@pytest.mark.asyncio
async def test_tool_override_false_wins_over_enabled_domain(db):
    catalog = await _catalog_with_settings(db, tool_overrides_json='{"clusters_list": false}')
    assert "clusters_list" not in catalog
    assert "clusters_create" in catalog  # rest of the domain still on


@pytest.mark.asyncio
async def test_tool_with_no_matching_domain_is_always_enabled_absent_override(db):
    # docs_search itself isn't an mcp tool, but a tool name matching no
    # TOOL_DOMAINS prefix at all would resolve domain=None -- verified via
    # the resolution helper directly, since there's no real such tool today.
    from app.services import assistant_tool_domains as atd

    row = assistant_tools.get_or_create_settings(db)
    overrides = assistant_tools.load_bool_map(row.tool_domain_overrides_json)
    domain = atd.domain_for_tool_name("totally_unregistered_tool")
    assert domain is None
    # callers must treat domain=None as always-enabled absent a tool_override
    tool_overrides = assistant_tools.load_bool_map(row.tool_overrides_json)
    resolved = tool_overrides.get("totally_unregistered_tool", True)
    assert resolved is True


# --- skills allowlist enforcement -----------------------------------------------


@pytest.mark.asyncio
async def test_wrap_skill_tool_list_postfilters_to_allowed_names():
    async def fake_skills_list(**kwargs):
        return [{"name": "a"}, {"name": "b"}, {"name": "c"}]

    wrapped = assistant_tools._wrap_skill_tool("skills_list", fake_skills_list, frozenset({"a", "c"}))
    result = await wrapped()
    assert result == [{"name": "a"}, {"name": "c"}]


@pytest.mark.asyncio
async def test_wrap_skill_tool_rejects_non_allowlisted_name_directly():
    called = []

    async def fake_skills_get(*, name):
        called.append(name)
        return {"name": name, "content": "secret"}

    wrapped = assistant_tools._wrap_skill_tool("skills_get", fake_skills_get, frozenset({"allowed-skill"}))

    rejected = await wrapped(name="not-allowed")
    assert "error" in rejected
    assert called == []  # never even called the underlying tool

    allowed = await wrapped(name="allowed-skill")
    assert allowed == {"name": "allowed-skill", "content": "secret"}
    assert called == ["allowed-skill"]


@pytest.mark.asyncio
async def test_wrap_skill_tool_never_raises_on_rejection():
    async def should_never_run(**kwargs):
        raise AssertionError("underlying tool should not be called for a rejected name")

    for name in ("skills_versions", "skills_files", "skills_file_read"):
        wrapped = assistant_tools._wrap_skill_tool(name, should_never_run, frozenset())
        result = await wrapped(name="anything")
        assert isinstance(result, dict) and "error" in result


@pytest.mark.asyncio
async def test_skills_tools_absent_from_catalog_when_allowlist_empty(db):
    catalog = await assistant_tools.get_catalog(db)
    for name in assistant_tools._READONLY_SKILL_TOOL_NAMES:
        assert name not in catalog


@pytest.mark.asyncio
async def test_skills_readonly_tools_present_when_allowlist_non_empty(db):
    db.add(models.AssistantSkillEnablement(skill_name="some-skill"))
    row = assistant_tools.get_or_create_settings(db)
    row.catalog_version = (row.catalog_version or 0) + 1
    db.commit()

    catalog = await assistant_tools.get_catalog(db)
    for name in assistant_tools._READONLY_SKILL_TOOL_NAMES:
        assert name in catalog, name
        assert catalog[name].risk == assistant_tools.READ_ONLY


@pytest.mark.asyncio
async def test_non_readonly_skills_tools_never_includable_even_with_allowlist(db):
    """The ~20 non-read-only skills_* tools (delete/upload/marketplace/
    instance/attach/etc.) stay admin-UI-only regardless of settings -- no
    override or allowlist ever re-enables them."""
    db.add(models.AssistantSkillEnablement(skill_name="some-skill"))
    row = assistant_tools.get_or_create_settings(db)
    row.catalog_version = (row.catalog_version or 0) + 1
    row.tool_overrides_json = '{"skills_delete": true, "skills_instance_upsert": true, "skills_attach": true}'
    db.commit()

    catalog = await assistant_tools.get_catalog(db)
    non_readonly_examples = [
        "skills_delete", "skills_delete_version", "skills_upload_preview", "skills_import",
        "skills_marketplace_status", "skills_sources_list", "skills_sources_add",
        "skills_sources_update", "skills_sources_delete", "skills_marketplace_browse",
        "skills_marketplace_preview", "skills_bridge_status", "skills_instances_list",
        "skills_instance_upsert", "skills_sync_tool", "skills_remove_tool",
        "skills_attachments", "skills_attach", "skills_detach", "skills_set_overlay",
    ]
    for name in non_readonly_examples:
        assert name not in catalog, f"{name} must never be includable"


# --- MAX_MCP_TOOLS domain-boundary truncation -----------------------------------


@pytest.mark.asyncio
async def test_truncation_drops_whole_domains_in_declared_order(db, monkeypatch):
    # Small enough that only the first couple of domains (in TOOL_DOMAINS'
    # declared order) fit; everything after must be dropped in full, not
    # truncated mid-domain.
    monkeypatch.setattr(assistant_tools, "MAX_MCP_TOOLS", 3)
    assistant_tools.reset_catalog_cache()

    result = await assistant_tools._get_catalog_result(db)

    assert result.dropped_domain_keys, "expected some domains to be dropped at MAX_MCP_TOOLS=3"
    # Whatever got dropped, none of that domain's tools leaked into the catalog.
    for key in result.dropped_domain_keys:
        domain = assistant_tool_domains.domain_by_key(key)
        assert domain is not None
        for prefix in domain.prefixes:
            leaked = [name for name in result.tools if name.startswith(prefix)]
            assert leaked == [], f"domain {key!r} was reported dropped but {leaked} leaked into the catalog"


@pytest.mark.asyncio
async def test_truncation_reported_via_describe_capabilities(db, monkeypatch):
    monkeypatch.setattr(assistant_tools, "MAX_MCP_TOOLS", 3)
    assistant_tools.reset_catalog_cache()

    info = await assistant_tools.describe_capabilities(db)
    assert info["truncated"] is True
    assert info["dropped_domain_keys"]
    assert info["max_tools"] == 3


# --- synthetic meta-tools --------------------------------------------------------


@pytest.mark.asyncio
async def test_assistant_list_capabilities_tool_is_read_only_and_present(db):
    catalog = await assistant_tools.get_catalog(db)
    tool = catalog[assistant_tools.ASSISTANT_LIST_CAPABILITIES_TOOL_NAME]
    assert tool.risk == assistant_tools.READ_ONLY
    spec = tool.to_openai_spec()
    assert spec["function"]["name"] == "assistant_list_capabilities"


@pytest.mark.asyncio
async def test_assistant_update_own_settings_tool_is_mutating_and_present(db):
    catalog = await assistant_tools.get_catalog(db)
    tool = catalog[assistant_tools.ASSISTANT_UPDATE_OWN_SETTINGS_TOOL_NAME]
    assert tool.risk == assistant_tools.MUTATING
    spec = tool.to_openai_spec()
    assert spec["function"]["name"] == "assistant_update_own_settings"


@pytest.mark.asyncio
async def test_describe_capabilities_shape(db):
    info = await assistant_tools.describe_capabilities(db)
    assert "domains" in info and isinstance(info["domains"], list)
    keys = {d["key"] for d in info["domains"]}
    assert keys == {d.key for d in assistant_tool_domains.TOOL_DOMAINS}
    assert set(info["always_on_tools"]) == {
        "docs_search", "assistant_list_capabilities", "assistant_update_own_settings",
    }
