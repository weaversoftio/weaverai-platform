# backend/tests/test_gateway_catalog.py
import json

from app.services import gateway_catalog
from app.services.gateway_catalog_build import snapshot_from_cost_map


def test_registry_has_the_main_providers_and_a_custom_endpoint():
    ids = set(gateway_catalog.PROVIDERS)
    assert {"openai", "anthropic", "azure", "gemini", "bedrock", "vertex_ai", "openai_compatible"} <= ids
    custom = gateway_catalog.PROVIDERS["openai_compatible"]
    assert custom.custom_endpoint is True
    assert {f.key for f in custom.fields if f.required} == {"api_base"}


def test_secret_fields_are_flagged():
    azure = {f.key: f for f in gateway_catalog.PROVIDERS["azure"].fields}
    assert azure["api_key"].secret is True
    assert azure["api_base"].secret is False
    assert azure["api_version"].required is True


def test_snapshot_from_cost_map_groups_strips_prefix_and_skips_noise():
    cost_map = {
        "sample_spec": {"litellm_provider": "openai", "mode": "chat"},
        "gpt-4o": {"litellm_provider": "openai", "mode": "chat"},
        "azure/gpt-4o": {"litellm_provider": "azure", "mode": "chat"},
        "text-embedding-3-small": {"litellm_provider": "openai", "mode": "embedding"},
        "gemini/gemini-1.5-pro": {"litellm_provider": "gemini", "mode": "chat"},
        "gemini-pro": {"litellm_provider": "vertex_ai-language-models", "mode": "chat"},
        "weird": {"litellm_provider": "openai"},  # no mode -> skipped
        "other": {"litellm_provider": "not-a-listed-provider", "mode": "chat"},
    }
    snap = snapshot_from_cost_map(cost_map)["providers"]
    assert {"id": "gpt-4o", "mode": "chat"} in snap["openai"]
    assert {"id": "text-embedding-3-small", "mode": "embedding"} in snap["openai"]
    assert {"id": "gpt-4o", "mode": "chat"} in snap["azure"]
    assert {"id": "gemini-1.5-pro", "mode": "chat"} in snap["gemini"]
    assert {"id": "gemini-pro", "mode": "chat"} in snap["vertex_ai"]
    assert all(m["id"] != "sample_spec" for m in snap["openai"])
    assert all(m["id"] != "weird" for m in snap["openai"])
    assert snap["anthropic"] == []


def test_build_catalog_attaches_models_and_always_allows_custom_ids(tmp_path, monkeypatch):
    path = tmp_path / "snap.json"
    path.write_text(json.dumps({"providers": {"openai": [{"id": "gpt-4o", "mode": "chat"}]}}))
    monkeypatch.setattr(gateway_catalog, "SNAPSHOT_PATH", path)
    gateway_catalog.reset_snapshot_cache()
    try:
        by_id = {p["id"]: p for p in gateway_catalog.build_catalog()}
        assert by_id["openai"]["models"] == [{"id": "gpt-4o", "mode": "chat"}]
        assert by_id["anthropic"]["models"] == []
        assert all(p["allow_custom_model"] for p in by_id.values())
        assert by_id["azure"]["fields"][0] == {
            "key": "api_key", "label": "API key", "required": True, "secret": True, "placeholder": "",
        }
    finally:
        gateway_catalog.reset_snapshot_cache()


def test_missing_snapshot_degrades_to_empty_model_lists(tmp_path, monkeypatch):
    monkeypatch.setattr(gateway_catalog, "SNAPSHOT_PATH", tmp_path / "does-not-exist.json")
    gateway_catalog.reset_snapshot_cache()
    try:
        assert all(p["models"] == [] for p in gateway_catalog.build_catalog())
    finally:
        gateway_catalog.reset_snapshot_cache()


def test_committed_snapshot_is_usable():
    gateway_catalog.reset_snapshot_cache()
    by_id = {p["id"]: p for p in gateway_catalog.build_catalog()}
    assert len(by_id["openai"]["models"]) > 5
    assert any(m["mode"] == "chat" for m in by_id["openai"]["models"])


def test_snapshot_skips_wildcards_size_keys_and_unsupported_modes():
    cost_map = {
        "openai/*": {"litellm_provider": "openai", "mode": "chat"},
        "256-x-256/dall-e-2": {"litellm_provider": "openai", "mode": "image_generation"},
        "standard/1024-x-1024/dall-e-3": {"litellm_provider": "openai", "mode": "image_generation"},
        "gpt-4o": {"litellm_provider": "openai", "mode": "chat"},
        "o1-pro": {"litellm_provider": "openai", "mode": "responses"},
        "omni-moderation": {"litellm_provider": "openai", "mode": "moderation"},
        "rr": {"litellm_provider": "openai", "mode": "rerank"},
    }
    ids = {m["id"] for m in snapshot_from_cost_map(cost_map)["providers"]["openai"]}
    assert ids == {"gpt-4o", "rr"}


def test_bedrock_converse_is_grouped_with_bedrock():
    assert "bedrock_converse" in gateway_catalog.PROVIDERS["bedrock"].catalog_providers
    cost_map = {
        "anthropic.claude-3": {"litellm_provider": "bedrock", "mode": "chat"},
        "anthropic.claude-4": {"litellm_provider": "bedrock_converse", "mode": "chat"},
    }
    ids = {m["id"] for m in snapshot_from_cost_map(cost_map)["providers"]["bedrock"]}
    assert ids == {"anthropic.claude-3", "anthropic.claude-4"}
