# backend/tests/test_gateway_models_service.py
import httpx
import pytest
import respx
from pydantic import ValidationError

from app import schemas
from app.services import gateway_models_service as svc
from app.services import litellm_client

GW = "http://gw:4000"


@pytest.fixture
def gateway(monkeypatch):
    monkeypatch.setattr(litellm_client, "_resolve_target", lambda db, gateway_only=False: (GW, "mk", False))


def _create(**over):
    base = dict(
        display_name="gpt4o", provider="openai", model="gpt-4o",
        credentials={"api_key": "sk-secret-123"}, limits=schemas.GatewayLimits(), mode="chat",
    )
    base.update(over)
    return schemas.GatewayModelCreate(**base)


# --- build_litellm_params -------------------------------------------------------


def test_params_for_openai():
    p = svc.build_litellm_params("openai", "gpt-4o", {"api_key": " sk-1 "}, {})
    assert p == {"model": "openai/gpt-4o", "api_key": "sk-1"}


def test_params_for_azure_need_base_and_version():
    with pytest.raises(svc.GatewayError) as e:
        svc.build_litellm_params("azure", "my-deployment", {"api_key": "k"}, {})
    assert e.value.status_code == 422
    assert "API base URL" in e.value.detail and "API version" in e.value.detail
    p = svc.build_litellm_params(
        "azure", "my-deployment",
        {"api_key": "k", "api_base": "https://r.openai.azure.com", "api_version": "2024-06-01"}, {},
    )
    assert p["model"] == "azure/my-deployment"


def test_params_for_bedrock_region():
    p = svc.build_litellm_params(
        "bedrock", "anthropic.claude-3-sonnet",
        {"aws_access_key_id": "AKIA1", "aws_secret_access_key": "s3cr3t", "aws_region_name": "us-east-1"}, {},
    )
    assert p["aws_region_name"] == "us-east-1" and p["model"] == "bedrock/anthropic.claude-3-sonnet"


def test_custom_endpoint_requires_a_url():
    with pytest.raises(svc.GatewayError) as e:
        svc.build_litellm_params("openai_compatible", "llama", {"api_key": "k"}, {})
    assert e.value.status_code == 422
    p = svc.build_litellm_params("openai_compatible", "llama", {"api_base": "http://x:8000/v1"}, {})
    assert p == {"model": "openai/llama", "api_base": "http://x:8000/v1"}


def test_unknown_provider_and_unknown_credential_keys_are_rejected():
    with pytest.raises(svc.GatewayError) as e:
        svc.build_litellm_params("nope", "m", {}, {})
    assert e.value.status_code == 422
    with pytest.raises(svc.GatewayError) as e:
        svc.build_litellm_params("openai", "m", {"api_key": "k", "extra_headers": "x"}, {})
    assert "extra_headers" in e.value.detail


def test_limits_are_mapped_and_a_period_needs_a_budget():
    p = svc.build_litellm_params(
        "openai", "m", {"api_key": "k"},
        {"max_budget": 25.0, "budget_duration": "30d", "rpm": 60, "tpm": None},
    )
    assert p["max_budget"] == 25.0 and p["budget_duration"] == "30d" and p["rpm"] == 60
    assert "tpm" not in p
    with pytest.raises(svc.GatewayError) as e:
        svc.build_litellm_params("openai", "m", {"api_key": "k"}, {"budget_duration": "30d"})
    assert e.value.status_code == 422


def test_display_name_rules():
    for bad in ("has space", "/leading", "", "a" * 129):
        with pytest.raises(ValidationError):
            _create(display_name=bad)
    assert _create(display_name="gpt-4o.mini_v2:prod").display_name == "gpt-4o.mini_v2:prod"


def test_scrub_masks_secrets_but_not_short_fragments():
    assert svc.scrub("bad key sk-secret-123 here", ["sk-secret-123"]) == "bad key *** here"
    assert svc.scrub("abc", ["ab"]) == "abc"


# --- entries ------------------------------------------------------------------------


def test_entry_from_litellm_never_exposes_the_key():
    e = svc.entry_from_litellm({
        "model_name": "gpt4o",
        "litellm_params": {"model": "openai/gpt-4o", "api_key": "sk-secret-123", "rpm": 60},
        "model_info": {"id": "abc", "mode": "chat"},
    })
    assert e is not None
    assert e["model_id"] == "abc" and e["provider"] == "openai" and e["rpm"] == 60
    assert e["has_api_key"] is True
    assert "sk-secret-123" not in repr(e)
    assert svc.entry_from_litellm({"litellm_params": {}}) is None


# --- LiteLLM calls ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_posts_model_new_with_mapped_payload(gateway):
    with respx.mock(base_url=GW) as r:
        r.get("/model/info").mock(return_value=httpx.Response(200, json={"data": []}))
        route = r.post("/model/new").mock(return_value=httpx.Response(200, json={"model_id": "id-1"}))
        out = await svc.create_model(None, _create(limits=schemas.GatewayLimits(rpm=60)))
    assert out == {"model_id": "id-1", "model_name": "gpt4o"}
    sent = route.calls.last.request
    assert sent.headers["authorization"] == "Bearer mk"
    import json as _json
    body = _json.loads(sent.content)
    assert body["model_name"] == "gpt4o"
    assert body["litellm_params"] == {"model": "openai/gpt-4o", "api_key": "sk-secret-123", "rpm": 60}
    assert body["model_info"] == {"mode": "chat"}


@pytest.mark.asyncio
async def test_create_duplicate_name_is_409(gateway):
    with respx.mock(base_url=GW, assert_all_called=False) as r:
        r.get("/model/info").mock(return_value=httpx.Response(200, json={"data": [
            {"model_name": "gpt4o", "litellm_params": {}, "model_info": {"id": "x"}}]}))
        new = r.post("/model/new")
        with pytest.raises(svc.GatewayError) as e:
            await svc.create_model(None, _create())
    assert e.value.status_code == 409
    assert not new.called


@pytest.mark.asyncio
async def test_create_scrubs_secret_from_upstream_error(gateway):
    with respx.mock(base_url=GW) as r:
        r.get("/model/info").mock(return_value=httpx.Response(200, json={"data": []}))
        r.post("/model/new").mock(return_value=httpx.Response(400, text="invalid api key sk-secret-123"))
        with pytest.raises(svc.GatewayError) as e:
            await svc.create_model(None, _create())
    assert e.value.status_code == 422
    assert "sk-secret-123" not in e.value.detail and "***" in e.value.detail


@pytest.mark.asyncio
async def test_gateway_not_installed_is_409(monkeypatch):
    monkeypatch.setattr(litellm_client, "_resolve_target", lambda db, gateway_only=False: None)
    with pytest.raises(svc.GatewayError) as e:
        await svc.list_entries(None)
    assert e.value.status_code == 409


@pytest.mark.asyncio
async def test_gateway_unreachable_is_502_and_scrubbed(gateway):
    with respx.mock(base_url=GW) as r:
        r.get("/model/info").mock(return_value=httpx.Response(200, json={"data": []}))
        r.post("/model/new").mock(side_effect=httpx.ConnectError("boom sk-secret-123"))
        with pytest.raises(svc.GatewayError) as e:
            await svc.create_model(None, _create())
    assert e.value.status_code == 502
    assert "sk-secret-123" not in e.value.detail


@pytest.mark.asyncio
async def test_list_entries_502_when_gateway_down(gateway):
    with respx.mock(base_url=GW) as r:
        r.get("/model/info").mock(return_value=httpx.Response(500, text="down"))
        with pytest.raises(svc.GatewayError) as e:
            await svc.list_entries(None)
    assert e.value.status_code == 502


@pytest.mark.asyncio
async def test_check_connection_success_failure_and_unsupported(gateway):
    with respx.mock(base_url=GW) as r:
        route = r.post("/health/test_connection")
        route.mock(return_value=httpx.Response(200, json={"status": "success"}))
        assert (await svc.check_connection(None, _create()))["ok"] is True
        route.mock(return_value=httpx.Response(200, json={"status": "error", "message": "bad key sk-secret-123"}))
        res = await svc.check_connection(None, _create())
        assert res["ok"] is False and "sk-secret-123" not in res["message"]
        route.mock(return_value=httpx.Response(404))
        assert (await svc.check_connection(None, _create()))["ok"] is None


def _info_one(r):
    r.get("/model/info").mock(return_value=httpx.Response(200, json={"data": [
        {"model_name": "gpt4o", "litellm_params": {"model": "openai/gpt-4o", "api_key": "x"},
         "model_info": {"id": "id-1"}}]}))


@pytest.mark.asyncio
async def test_update_sends_only_changed_params(gateway):
    update = schemas.GatewayModelUpdate(credentials={"api_key": "   "}, limits=schemas.GatewayLimits(rpm=10))
    with respx.mock(base_url=GW) as r:
        _info_one(r)
        route = r.post("/model/update").mock(return_value=httpx.Response(200, json={}))
        res = await svc.update_model(None, "id-1", update)
    import json as _json
    body = _json.loads(route.calls.last.request.content)
    assert body == {"model_info": {"id": "id-1"}, "litellm_params": {"rpm": 10}}
    assert res == {"model_id": "id-1", "model_name": "gpt4o"}


@pytest.mark.asyncio
async def test_update_noop_makes_no_update_call(gateway):
    update = schemas.GatewayModelUpdate(credentials={"api_key": "  "}, limits=schemas.GatewayLimits())
    with respx.mock(base_url=GW, assert_all_called=False) as r:
        _info_one(r)
        route = r.post("/model/update").mock(return_value=httpx.Response(200, json={}))
        res = await svc.update_model(None, "id-1", update)
        assert not route.called
    assert res == {"model_id": "id-1", "model_name": "gpt4o"}


@pytest.mark.asyncio
async def test_update_does_not_forward_display_name(gateway):
    update = schemas.GatewayModelUpdate(display_name="renamed", limits=schemas.GatewayLimits(rpm=3))
    with respx.mock(base_url=GW) as r:
        _info_one(r)
        route = r.post("/model/update").mock(return_value=httpx.Response(200, json={}))
        res = await svc.update_model(None, "id-1", update)
    assert b"renamed" not in route.calls.last.request.content
    assert res["model_name"] == "gpt4o"


@pytest.mark.asyncio
async def test_update_unknown_id_is_404_and_unknown_credential_key_is_422(gateway):
    with respx.mock(base_url=GW) as r:
        r.get("/model/info").mock(return_value=httpx.Response(200, json={"data": []}))
        with pytest.raises(svc.GatewayError) as e:
            await svc.update_model(None, "nope", schemas.GatewayModelUpdate(limits=schemas.GatewayLimits(rpm=1)))
        assert e.value.status_code == 404
    with respx.mock(base_url=GW, assert_all_called=False) as r:
        r.get("/model/info").mock(return_value=httpx.Response(200, json={"data": [
            {"model_name": "a", "litellm_params": {}, "model_info": {"id": "id-1"}}]}))
        with pytest.raises(svc.GatewayError) as e:
            await svc.update_model(None, "id-1", schemas.GatewayModelUpdate(credentials={"extra_headers": "x"}))
        assert e.value.status_code == 422


@pytest.mark.asyncio
async def test_delete_posts_model_delete(gateway):
    import json as _json
    with respx.mock(base_url=GW) as r:
        route = r.post("/model/delete").mock(return_value=httpx.Response(200, json={}))
        await svc.delete_model(None, "id-1")
    assert _json.loads(route.calls.last.request.content) == {"id": "id-1"}
    with respx.mock(base_url=GW) as r:
        r.post("/model/delete").mock(return_value=httpx.Response(404, text="not found"))
        with pytest.raises(svc.GatewayError) as e:
            await svc.delete_model(None, "id-1")
    assert e.value.status_code == 404


# --- review fix round 1 ---------------------------------------------------------------

VERTEX = '{"type": "service_account",\n "private_key": "-----BEGIN KEY-----\\nabc\\n-----END KEY-----"}'


def test_scrub_masks_json_escaped_multiline_secret():
    import json as _json
    escaped = _json.dumps(VERTEX)[1:-1]
    out = svc.scrub(f"raw {VERTEX} esc {escaped}", [VERTEX])
    assert VERTEX not in out and escaped not in out and "***" in out


@pytest.mark.asyncio
async def test_create_scrubs_json_escaped_vertex_credentials(gateway):
    import json as _json
    escaped = _json.dumps(VERTEX)[1:-1]
    payload = _create(
        provider="vertex_ai", model="gemini-1.5-pro",
        credentials={"vertex_credentials": VERTEX, "vertex_project": "p", "vertex_location": "us-central1"},
    )
    with respx.mock(base_url=GW) as r:
        r.get("/model/info").mock(return_value=httpx.Response(200, json={"data": []}))
        r.post("/model/new").mock(return_value=httpx.Response(400, text=f"bad creds: {escaped}"))
        with pytest.raises(svc.GatewayError) as e:
            await svc.create_model(None, payload)
    assert e.value.status_code == 422
    assert VERTEX not in e.value.detail and escaped not in e.value.detail


def _entry(**params):
    return {"data": [{"model_name": "a", "litellm_params": params, "model_info": {"id": "id-1"}}]}


@pytest.mark.asyncio
async def test_update_budget_duration_only_uses_existing_budget(gateway):
    import json as _json
    with respx.mock(base_url=GW) as r:
        r.get("/model/info").mock(return_value=httpx.Response(200, json=_entry(model="openai/m", max_budget=5)))
        route = r.post("/model/update").mock(return_value=httpx.Response(200, json={}))
        await svc.update_model(None, "id-1", schemas.GatewayModelUpdate(limits=schemas.GatewayLimits(budget_duration="7d")))
    assert _json.loads(route.calls.last.request.content) == {
        "model_info": {"id": "id-1"}, "litellm_params": {"budget_duration": "7d"}}


@pytest.mark.asyncio
async def test_update_budget_duration_without_any_budget_is_422(gateway):
    with respx.mock(base_url=GW) as r:
        r.get("/model/info").mock(return_value=httpx.Response(200, json=_entry(model="openai/m")))
        with pytest.raises(svc.GatewayError) as e:
            await svc.update_model(None, "id-1", schemas.GatewayModelUpdate(limits=schemas.GatewayLimits(budget_duration="7d")))
    assert e.value.status_code == 422


def test_empty_model_id_is_422():
    with pytest.raises(svc.GatewayError) as e:
        svc.build_litellm_params("openai", "   ", {"api_key": "k"}, {})
    assert e.value.status_code == 422 and "Model id" in e.value.detail


def test_has_api_key_for_bedrock_and_vertex_entries():
    for params in ({"model": "bedrock/x", "aws_secret_access_key": "s3cr3tvalue"},
                   {"model": "bedrock/x", "aws_access_key_id": "AKIA1234"},
                   {"model": "vertex_ai/x", "vertex_credentials": VERTEX}):
        e = svc.entry_from_litellm({"model_name": "n", "litellm_params": params, "model_info": {}})
        assert e["has_api_key"] is True
        assert "s3cr3tvalue" not in repr(e) and "AKIA1234" not in repr(e) and "private_key" not in repr(e)


@pytest.mark.asyncio
async def test_check_connection_result_error_is_failure_and_limits_not_sent(gateway):
    import json as _json
    with respx.mock(base_url=GW) as r:
        route = r.post("/health/test_connection").mock(return_value=httpx.Response(
            200, json={"status": "success", "result": {"error": "AuthenticationError sk-secret-123"}}))
        res = await svc.check_connection(
            None, _create(limits=schemas.GatewayLimits(max_budget=5, budget_duration="7d", rpm=2, tpm=9)))
    assert res["ok"] is False and "sk-secret-123" not in res["message"]
    sent = _json.loads(route.calls.last.request.content)["litellm_params"]
    assert not ({"max_budget", "budget_duration", "rpm", "tpm"} & set(sent))


def test_entry_from_litellm_db_model():
    base = {"model_name": "n", "litellm_params": {}}
    assert svc.entry_from_litellm({**base, "model_info": {"db_model": True}})["db_model"] is True
    assert svc.entry_from_litellm({**base, "model_info": {"db_model": False}})["db_model"] is False
    assert svc.entry_from_litellm({**base, "model_info": {}})["db_model"] is None
