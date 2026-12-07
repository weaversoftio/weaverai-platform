# backend/app/services/gateway_catalog.py
"""Provider registry and model catalog for the gateway model wizard.

Credential fields per provider are maintained by hand here (the source of truth for
what the wizard asks for and what the API accepts). Per-provider model lists come
from a bundled snapshot of LiteLLM's public model cost map, regenerated with
`python -m app.services.gateway_catalog_build`. Every provider also accepts a custom
model id, so a stale snapshot never blocks a user.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Tuple

SNAPSHOT_PATH = Path(__file__).resolve().parent.parent / "data" / "gateway_catalog.json"


@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    required: bool = False
    secret: bool = False
    placeholder: str = ""


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    label: str
    litellm_prefix: str
    fields: Tuple[FieldSpec, ...]
    # LiteLLM `litellm_provider` values (exact, or `<value>-suffix`) that feed this
    # provider's model list in the cost map.
    catalog_providers: Tuple[str, ...] = ()
    custom_endpoint: bool = False


def _api_key(required: bool = True) -> FieldSpec:
    return FieldSpec("api_key", "API key", required=required, secret=True)


def _api_base(required: bool = False, placeholder: str = "") -> FieldSpec:
    return FieldSpec("api_base", "API base URL", required=required, placeholder=placeholder)


_PROVIDER_LIST: Tuple[ProviderSpec, ...] = (
    ProviderSpec("openai", "OpenAI", "openai",
                 (_api_key(), _api_base(placeholder="https://api.openai.com/v1")), ("openai",)),
    ProviderSpec("anthropic", "Anthropic", "anthropic", (_api_key(),), ("anthropic",)),
    ProviderSpec("azure", "Azure OpenAI", "azure", (
        _api_key(),
        _api_base(required=True, placeholder="https://<resource>.openai.azure.com"),
        FieldSpec("api_version", "API version", required=True, placeholder="2024-06-01"),
    ), ("azure",)),
    ProviderSpec("gemini", "Google Gemini (AI Studio)", "gemini", (_api_key(),), ("gemini",)),
    ProviderSpec("bedrock", "AWS Bedrock", "bedrock", (
        FieldSpec("aws_access_key_id", "AWS access key ID", required=True, secret=True),
        FieldSpec("aws_secret_access_key", "AWS secret access key", required=True, secret=True),
        FieldSpec("aws_region_name", "AWS region", required=True, placeholder="us-east-1"),
    ), ("bedrock", "bedrock_converse")),
    ProviderSpec("vertex_ai", "Google Vertex AI", "vertex_ai", (
        FieldSpec("vertex_project", "GCP project ID", required=True),
        FieldSpec("vertex_location", "Location", required=True, placeholder="us-central1"),
        FieldSpec("vertex_credentials", "Service account JSON", required=True, secret=True),
    ), ("vertex_ai",)),
    ProviderSpec("groq", "Groq", "groq", (_api_key(),), ("groq",)),
    ProviderSpec("mistral", "Mistral AI", "mistral", (_api_key(),), ("mistral",)),
    ProviderSpec("cohere", "Cohere", "cohere", (_api_key(),), ("cohere", "cohere_chat")),
    ProviderSpec("deepseek", "DeepSeek", "deepseek", (_api_key(),), ("deepseek",)),
    ProviderSpec("together_ai", "Together AI", "together_ai", (_api_key(),), ("together_ai",)),
    ProviderSpec("ollama", "Ollama", "ollama",
                 (_api_base(required=True, placeholder="http://ollama:11434"),), ("ollama",)),
    ProviderSpec("openai_compatible", "Custom endpoint (OpenAI-compatible)", "openai", (
        _api_base(required=True, placeholder="https://my-server/v1"),
        _api_key(required=False),
    ), (), custom_endpoint=True),
)

PROVIDERS: Dict[str, ProviderSpec] = {p.id: p for p in _PROVIDER_LIST}


@lru_cache(maxsize=1)
def _snapshot() -> Dict[str, List[dict]]:
    try:
        data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    providers = data.get("providers") if isinstance(data, dict) else None
    return providers if isinstance(providers, dict) else {}


def reset_snapshot_cache() -> None:
    _snapshot.cache_clear()


def build_catalog() -> List[dict]:
    snap = _snapshot()
    return [
        {
            "id": spec.id,
            "label": spec.label,
            "fields": [
                {"key": f.key, "label": f.label, "required": f.required,
                 "secret": f.secret, "placeholder": f.placeholder}
                for f in spec.fields
            ],
            "models": list(snap.get(spec.id, [])),
            "allow_custom_model": True,
        }
        for spec in PROVIDERS.values()
    ]
