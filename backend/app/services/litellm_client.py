"""Client for the model backend the Platform Assistant talks to: by default the
platform's own LiteLLM gateway (the `litellm` infrastructure component), or an
admin-configured custom OpenAI-compatible endpoint (`AssistantSettings.custom_api_base`)
when one is set instead -- see `_resolve_target`.

Factors the master-key-extraction + gateway-base-url-construction logic out of
`inference_service.add_model_to_gateway` (see there for the original inline
version) so it can be shared with the Platform Assistant, which needs the
same gateway to serve chat completions and to list already-registered models.
"""
import json
import logging
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

import httpx
import yaml
from sqlalchemy.orm import Session

from app import models
from app.services import component_service

logger = logging.getLogger(__name__)


def _is_litellm_installed(db: Session) -> bool:
    """Whether the LiteLLM gateway is configured well enough to attempt a call.

    Deliberately does NOT trust `InfrastructureComponent.status` alone —
    that bookkeeping can drift from live cluster state (the same class of
    gap fixed for Database Dumps in 1.3.2: a component that's live and
    healthy in the cluster, whether installed by hand or via an upgrade
    that didn't update this row, can still have a stale "uninstalled"
    status). A resolvable master key is a much more direct signal that the
    gateway is actually configured; an actually unreachable/misconfigured
    gateway still surfaces as a clear error from the HTTP call itself.
    """
    comp = db.query(models.InfrastructureComponent).filter(
        models.InfrastructureComponent.name == "litellm"
    ).first()
    if not comp:
        return False
    return get_gateway_master_key(db) is not None


def _extract_litellm_master_key(values_yaml: str) -> Optional[str]:
    """Extract the LiteLLM proxy master key from the component's values.yaml."""
    if not values_yaml:
        return None

    parsed = yaml.safe_load(values_yaml) or {}
    env_vars = parsed.get("envVars") or {}

    direct = env_vars.get("PROXY_MASTER_KEY")
    if direct:
        return str(direct)

    # Some configs reference os.environ/PROXY_MASTER_KEY in proxy_config.
    proxy_cfg = parsed.get("proxy_config") or {}
    general_settings = proxy_cfg.get("general_settings") or {}
    ref = general_settings.get("master_key")
    if isinstance(ref, str) and ref.startswith("os.environ/"):
        env_name = ref.split("/", 1)[1]
        ref_value = env_vars.get(env_name)
        if ref_value:
            return str(ref_value)

    return None


def get_gateway_master_key(db: Session) -> Optional[str]:
    """Master key for the platform's LiteLLM proxy, or None if it can't be
    resolved from the component's values.yaml."""
    gateway_vars = component_service.get_gateway_component_variables("litellm")
    return _extract_litellm_master_key(gateway_vars.get("values_yaml") or "")


def get_gateway_base_url(db: Session) -> str:
    """In-cluster base URL of the platform's LiteLLM proxy Service."""
    gateway_component = db.query(models.InfrastructureComponent).filter(
        models.InfrastructureComponent.name == "litellm"
    ).first()
    gateway_namespace = (gateway_component.namespace if gateway_component else None) or "inference"

    gateway_vars = component_service.get_gateway_component_variables("litellm")
    try:
        release_def = (gateway_vars.get("pipeline_vars") or {}).get("RELEASE_NAME")
        if isinstance(release_def, dict):
            release_name = release_def.get("default") or "litellm"
        elif isinstance(release_def, str) and release_def.strip():
            release_name = release_def.strip()
        else:
            release_name = "litellm"
    except Exception:
        release_name = "litellm"

    # The URL addresses the Service, so callers must use the Service port
    # (4000), not a deployment's container port.
    return f"http://{release_name}.{gateway_namespace}.svc.cluster.local:4000"


def _resolve_target(db: Session, gateway_only: bool = False) -> Optional[Tuple[str, Optional[str], bool]]:
    """Returns (base_url, api_key_or_None, is_custom). A custom endpoint configured in
    AssistantSettings takes priority over the platform's own LiteLLM gateway,
    unless `gateway_only` is set (callers that must show the gateway itself).
    """
    settings_row = None if gateway_only else db.query(models.AssistantSettings).first()
    if settings_row and settings_row.custom_api_base:
        api_key = None
        if settings_row.custom_api_key_encrypted:
            from app.services import registry_credentials_service

            try:
                api_key = registry_credentials_service.decrypt_secret(settings_row.custom_api_key_encrypted)
            except ValueError:
                logger.error("litellm_client: failed to decrypt stored custom API key")
        return settings_row.custom_api_base.rstrip("/"), api_key, True

    if not _is_litellm_installed(db):
        return None
    master_key = get_gateway_master_key(db)
    if not master_key:
        return None
    return get_gateway_base_url(db), master_key, False


async def chat_completion(
    db: Session,
    *,
    model: str,
    messages: List[dict],
    tools: Optional[List[dict]] = None,
    stream: bool = True,
) -> Optional[Any]:
    """POST an OpenAI-compatible chat completion to the platform's LiteLLM
    proxy at `{gateway_base_url}/v1/chat/completions`.

    Mirrors `add_model_to_gateway`'s "return a clear error, don't raise"
    convention — there that's a `(success, message, data)` tuple; here,
    since callers need either a full response or a live SSE stream, `None`
    (with the reason logged) is the natural non-raising sentinel for both the
    "LiteLLM isn't installed" and "gateway unreachable" cases.

    - `stream=False`: returns the awaited `httpx.Response` (fully buffered;
      the client used to make the call has already been closed).
    - `stream=True` (default): returns an async generator yielding raw SSE
      lines as `bytes`, so a caller can forward them without buffering the
      whole response — the generator owns its own `httpx.AsyncClient` and
      closes it when exhausted/cancelled.
    """
    target = _resolve_target(db)
    if target is None:
        logger.warning("chat_completion: no usable model backend (LiteLLM gateway not installed/configured)")
        return None
    base_url, api_key, is_custom = target

    body: Dict[str, Any] = {"model": model, "messages": messages, "stream": stream}
    if tools:
        body["tools"] = tools
    headers: Dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    completions_url = f"{base_url}/chat/completions" if is_custom else f"{base_url}/v1/chat/completions"

    if not stream:
        async with httpx.AsyncClient(timeout=120.0) as client:
            try:
                return await client.post(completions_url, json=body, headers=headers)
            except httpx.HTTPError as e:
                logger.warning("chat_completion: failed to reach model backend: %s", e)
                return None

    def _error_chunk(text: str) -> bytes:
        """Shaped exactly like a real OpenAI streaming delta so the existing
        SSE consumer (assistant_service._consume_stream, which only looks for
        `data: {...}` lines with a `choices[0].delta.content`) surfaces this
        as the assistant's visible reply with zero special-casing — instead
        of the previous behavior, where a non-2xx response's plain error
        JSON body didn't start with "data:", so the consumer silently
        ignored every line and the turn ended with an empty, invisible
        assistant message and no error anywhere.
        """
        chunk = {"choices": [{"delta": {"content": text}}]}
        return (f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n").encode()

    async def _stream_lines() -> AsyncIterator[bytes]:
        client = httpx.AsyncClient(timeout=httpx.Timeout(connect=10.0, read=None, write=60.0, pool=60.0))
        try:
            async with client.stream(
                "POST", completions_url, json=body, headers=headers
            ) as resp:
                if resp.status_code >= 400:
                    raw = await resp.aread()
                    text = raw.decode("utf-8", errors="ignore")
                    detail = text
                    try:
                        parsed = json.loads(text)
                        if isinstance(parsed, dict):
                            detail = (parsed.get("error") or {}).get("message") or text
                    except ValueError:
                        pass
                    detail = detail[:800]
                    logger.warning(
                        "chat_completion: LiteLLM gateway returned HTTP %s: %s",
                        resp.status_code, detail,
                    )
                    yield _error_chunk(
                        f"The model backend returned an error (HTTP {resp.status_code}): {detail}"
                    )
                    return
                async for line in resp.aiter_lines():
                    if line:
                        yield (line + "\n").encode()
        except httpx.HTTPError as e:
            logger.warning("chat_completion: streaming request to LiteLLM gateway failed: %s", e)
            yield _error_chunk(f"Couldn't reach the model backend: {e}")
        finally:
            await client.aclose()

    return _stream_lines()


async def list_models(db: Session, gateway_only: bool = False) -> Optional[List[dict]]:
    """List models currently registered on the platform's LiteLLM proxy.

    Uses LiteLLM's admin endpoint `GET /model/info` rather than the
    OpenAI-compatible `GET /v1/models`: `/model/info` returns each model's
    full `litellm_params`/`model_info` (provider, api_base, mode, ...), the
    richer shape a chat-orchestration layer or admin UI needs to show what's
    actually registered — `/v1/models` only gives bare `{id, object, ...}`
    entries with no backend detail.
    """
    target = _resolve_target(db, gateway_only=gateway_only)
    if target is None:
        logger.warning("list_models: no usable model backend (LiteLLM gateway not installed/configured)")
        return None
    base_url, api_key, is_custom = target

    headers: Dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    models_url = f"{base_url}/models" if is_custom else f"{base_url}/model/info"

    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            resp = await client.get(models_url, headers=headers)
        except httpx.HTTPError as e:
            logger.warning("list_models: failed to reach model backend: %s", e)
            return None

    if resp.status_code >= 400:
        logger.warning("list_models: backend returned HTTP %s: %s", resp.status_code, resp.text.strip()[:200])
        return None

    try:
        data = resp.json()
    except ValueError:
        logger.warning("list_models: backend returned a non-JSON response")
        return None

    models_list = data.get("data") if isinstance(data, dict) else data
    if not isinstance(models_list, list):
        return []

    if is_custom:
        for entry in models_list:
            if isinstance(entry, dict):
                entry.setdefault("model_name", entry.get("id"))

    return models_list
