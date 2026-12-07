# backend/app/services/gateway_catalog_build.py
"""Regenerate backend/app/data/gateway_catalog.json from LiteLLM's public cost map.

Run from `backend/`:  python -m app.services.gateway_catalog_build
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict

from app.services.gateway_catalog import PROVIDERS, SNAPSHOT_PATH

COST_MAP_URL = (
    "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json"
)


_KEEP_MODES = frozenset(
    {"chat", "completion", "embedding", "image_generation", "audio_transcription", "audio_speech", "rerank"}
)
_SIZE_KEY = re.compile(r"(^|/)\d+-x-\d+/")


def snapshot_from_cost_map(cost_map: Dict[str, Any]) -> Dict[str, Any]:
    grouped: Dict[str, Dict[str, str]] = {pid: {} for pid in PROVIDERS}
    for key, entry in cost_map.items():
        if key == "sample_spec" or not isinstance(entry, dict):
            continue
        if "*" in key or _SIZE_KEY.search(key):
            continue
        litellm_provider = entry.get("litellm_provider")
        mode = entry.get("mode")
        if not isinstance(litellm_provider, str) or mode not in _KEEP_MODES:
            continue
        for spec in PROVIDERS.values():
            if any(litellm_provider == c or litellm_provider.startswith(c + "-") for c in spec.catalog_providers):
                base = litellm_provider.split("-", 1)[0]
                model_id = key[len(base) + 1:] if key.startswith(base + "/") else key
                grouped[spec.id][model_id] = mode
                break
    return {
        "generated_from": COST_MAP_URL,
        "providers": {
            pid: [{"id": m, "mode": mode} for m, mode in sorted(models.items())]
            for pid, models in grouped.items()
        },
    }


def main() -> None:
    import httpx

    resp = httpx.get(COST_MAP_URL, timeout=60.0, follow_redirects=True)
    resp.raise_for_status()
    snapshot = snapshot_from_cost_map(resp.json())
    SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT_PATH.write_text(json.dumps(snapshot, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    counts = {pid: len(models) for pid, models in snapshot["providers"].items()}
    print(f"wrote {SNAPSHOT_PATH} {counts}")


if __name__ == "__main__":
    main()
