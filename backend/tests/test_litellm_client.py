"""Tests for `litellm_client._resolve_target` and the `is_custom` URL branching
it drives in `chat_completion`/`list_models`: an admin-configured custom
OpenAI-compatible endpoint (`AssistantSettings.custom_api_base`) takes priority
over the platform's own LiteLLM gateway, and each target speaks a different
URL shape (`/v1/chat/completions`+`/model/info` for LiteLLM vs.
`/chat/completions`+`/models` for a generic custom endpoint).
"""
import httpx
import pytest
import respx
from cryptography.fernet import Fernet

from app import models
from app.services import litellm_client, registry_credentials_service


def _install_gateway(db, master_key="test-master-key", namespace="inference"):
    db.add(models.InfrastructureComponent(
        name="litellm", version="1.0.0", status="installed", namespace=namespace,
    ))
    db.commit()


def _mock_gateway_vars(monkeypatch, master_key="test-master-key"):
    monkeypatch.setattr(
        litellm_client.component_service,
        "get_gateway_component_variables",
        lambda name: {
            "values_yaml": f"envVars:\n  PROXY_MASTER_KEY: {master_key}\n",
            "pipeline_vars": {},
        },
    )


# --- _resolve_target ---------------------------------------------------------


def test_resolve_target_custom_endpoint_takes_priority_over_installed_gateway(db, monkeypatch):
    _install_gateway(db)
    _mock_gateway_vars(monkeypatch)
    db.add(models.AssistantSettings(custom_api_base="https://api.example.com"))
    db.commit()

    assert litellm_client._resolve_target(db) == ("https://api.example.com", None, True)


def test_resolve_target_custom_endpoint_decrypts_key(db, monkeypatch):
    monkeypatch.setenv("REGISTRY_CREDENTIALS_FERNET_KEY", Fernet.generate_key().decode())
    encrypted = registry_credentials_service.encrypt_secret("sk-real")
    db.add(models.AssistantSettings(
        custom_api_base="https://api.example.com", custom_api_key_encrypted=encrypted,
    ))
    db.commit()

    base_url, api_key, is_custom = litellm_client._resolve_target(db)
    assert base_url == "https://api.example.com"
    assert api_key == "sk-real"
    assert is_custom is True


def test_resolve_target_decrypt_failure_falls_through_without_raising(db, monkeypatch):
    monkeypatch.setenv("REGISTRY_CREDENTIALS_FERNET_KEY", Fernet.generate_key().decode())
    db.add(models.AssistantSettings(
        custom_api_base="https://api.example.com",
        custom_api_key_encrypted="not-a-valid-fernet-token",
    ))
    db.commit()

    base_url, api_key, is_custom = litellm_client._resolve_target(db)
    assert base_url == "https://api.example.com"
    assert api_key is None
    assert is_custom is True


def test_resolve_target_strips_trailing_slash(db):
    db.add(models.AssistantSettings(custom_api_base="https://api.example.com/v1/"))
    db.commit()

    base_url, _api_key, _is_custom = litellm_client._resolve_target(db)
    assert base_url == "https://api.example.com/v1"


def test_resolve_target_falls_back_to_gateway_when_no_custom_base(db, monkeypatch):
    _install_gateway(db)
    _mock_gateway_vars(monkeypatch)

    base_url, api_key, is_custom = litellm_client._resolve_target(db)
    assert is_custom is False
    assert api_key == "test-master-key"
    assert base_url == litellm_client.get_gateway_base_url(db)


def test_resolve_target_none_when_neither_configured(db):
    assert litellm_client._resolve_target(db) is None


# --- chat_completion ----------------------------------------------------------


@pytest.mark.asyncio
async def test_chat_completion_custom_endpoint_url_and_no_bearer_when_no_key(db):
    db.add(models.AssistantSettings(custom_api_base="https://api.example.com"))
    db.commit()

    with respx.mock(base_url="https://api.example.com") as r:
        route = r.post("/chat/completions").mock(return_value=httpx.Response(200, json={"id": "x"}))
        resp = await litellm_client.chat_completion(
            db, model="m", messages=[{"role": "user", "content": "hi"}], stream=False,
        )
        assert route.called
        assert resp.status_code == 200
        assert "Authorization" not in route.calls.last.request.headers


@pytest.mark.asyncio
async def test_chat_completion_custom_endpoint_sends_bearer_key(db, monkeypatch):
    monkeypatch.setenv("REGISTRY_CREDENTIALS_FERNET_KEY", Fernet.generate_key().decode())
    db.add(models.AssistantSettings(
        custom_api_base="https://api.example.com",
        custom_api_key_encrypted=registry_credentials_service.encrypt_secret("sk-real"),
    ))
    db.commit()

    with respx.mock(base_url="https://api.example.com") as r:
        route = r.post("/chat/completions").mock(return_value=httpx.Response(200, json={"id": "x"}))
        await litellm_client.chat_completion(
            db, model="m", messages=[{"role": "user", "content": "hi"}], stream=False,
        )
        assert route.calls.last.request.headers["Authorization"] == "Bearer sk-real"


@pytest.mark.asyncio
async def test_chat_completion_gateway_uses_v1_prefix(db, monkeypatch):
    _install_gateway(db)
    _mock_gateway_vars(monkeypatch)

    with respx.mock(base_url="http://litellm.inference.svc.cluster.local:4000") as r:
        route = r.post("/v1/chat/completions").mock(return_value=httpx.Response(200, json={"id": "x"}))
        await litellm_client.chat_completion(
            db, model="m", messages=[{"role": "user", "content": "hi"}], stream=False,
        )
        assert route.called
        assert route.calls.last.request.headers["Authorization"] == "Bearer test-master-key"


# --- list_models ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_models_custom_endpoint_hits_models_path_and_backfills_model_name(db):
    db.add(models.AssistantSettings(custom_api_base="https://api.example.com"))
    db.commit()

    with respx.mock(base_url="https://api.example.com") as r:
        r.get("/models").mock(return_value=httpx.Response(200, json={
            "data": [{"id": "gpt-4o-mini"}, {"id": "x", "model_name": "already-set"}],
        }))
        result = await litellm_client.list_models(db)

    assert result[0]["model_name"] == "gpt-4o-mini"
    assert result[1]["model_name"] == "already-set"


@pytest.mark.asyncio
async def test_list_models_gateway_hits_model_info_path(db, monkeypatch):
    _install_gateway(db)
    _mock_gateway_vars(monkeypatch)

    with respx.mock(base_url="http://litellm.inference.svc.cluster.local:4000") as r:
        route = r.get("/model/info").mock(return_value=httpx.Response(200, json={
            "data": [{"model_name": "m1"}],
        }))
        result = await litellm_client.list_models(db)

    assert route.called
    assert result == [{"model_name": "m1"}]


@pytest.mark.asyncio
async def test_list_models_none_when_unconfigured(db):
    assert await litellm_client.list_models(db) is None
