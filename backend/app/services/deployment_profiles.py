"""Backend-owned gallery deployment profiles (CPU/memory/vLLM defaults)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

COMMITTED_UTILIZATION_SOFT_CAP = 0.90
_UTIL_RE = re.compile(r"--gpu-memory-utilization\s+([0-9]*\.?[0-9]+)")

# Context tiers (tokens). vLLM refuses ``--max-model-len`` above the model's
# ``max_position_embeddings``, so profile contexts are clamped to the model's
# native window when the gallery metadata is known (see ``effective_max_model_len``).
CONTEXT_8K = 8192
CONTEXT_16K = 16384
CONTEXT_32K = 32768
CONTEXT_128K = 131072
CONTEXT_256K = 262144  # Qwen-class native ~256K (replaces approximate CONTEXT_200K)

# Backward-compat alias for older imports/tests.
CONTEXT_200K = CONTEXT_256K

_GIB = 1024 ** 3


@dataclass(frozen=True)
class DeploymentProfile:
    key: str
    label: str
    description: str
    good_for: str
    cpu_request: str
    cpu_limit: str
    memory_request: str
    memory_limit: str
    gpu_count: int
    gpu_memory_utilization: Optional[float]
    max_model_len: int
    tensor_parallel_size: int
    min_weight_bytes: int = 0
    max_weight_bytes: Optional[int] = None
    # Group shown as a section heading: "by-size" or "by-context".
    group: str = "by-size"
    # Band chip text for the UI (weight or context band).
    band: str = ""
    # Long-context tiers are pointless (and fail in vLLM) when the model's
    # native window is smaller than this. ``None`` = no requirement.
    min_model_context: Optional[int] = None


PROFILES: Tuple[DeploymentProfile, ...] = (
    DeploymentProfile(
        key="embedding-small",
        label="Embedding / reranker",
        description="Pooling models only. Reserves a sliver of VRAM so a chat model can share the same card.",
        good_for="1–4 GiB embedding and reranker models",
        band="≤4 GiB",
        cpu_request="2",
        cpu_limit="4",
        memory_request="4Gi",
        memory_limit="8Gi",
        gpu_count=1,
        gpu_memory_utilization=0.03,
        max_model_len=CONTEXT_8K,
        tensor_parallel_size=1,
        max_weight_bytes=4 * _GIB,
        group="by-size",
    ),
    DeploymentProfile(
        key="chat-small",
        label="Size · Small (<8 GiB)",
        description="Compact instruct models that fit alongside other tenants on a shared card.",
        good_for="Chat and classification under 8 GiB weights",
        band="<8 GiB",
        cpu_request="2",
        cpu_limit="8",
        memory_request="8Gi",
        memory_limit="16Gi",
        gpu_count=1,
        gpu_memory_utilization=0.15,
        max_model_len=CONTEXT_8K,
        tensor_parallel_size=1,
        max_weight_bytes=8 * _GIB,
        group="by-size",
    ),
    DeploymentProfile(
        key="chat-medium",
        label="Size · Medium (8–20 GiB)",
        description="Mid-size LLMs. Reserves about a third of the card for weights plus KV cache.",
        good_for="8–20 GiB chat models",
        band="8–20 GiB",
        cpu_request="4",
        cpu_limit="12",
        memory_request="16Gi",
        memory_limit="32Gi",
        gpu_count=1,
        gpu_memory_utilization=0.35,
        max_model_len=CONTEXT_16K,
        tensor_parallel_size=1,
        min_weight_bytes=8 * _GIB,
        max_weight_bytes=20 * _GIB,
        group="by-size",
    ),
    DeploymentProfile(
        key="chat-large",
        label="Size · Large (20 GiB+)",
        description="Large LLMs that should own most of a card. Deploy these before smaller tenants.",
        good_for="20 GiB+ chat models (Qwen / 70B-class)",
        band="20 GiB+",
        cpu_request="8",
        cpu_limit="24",
        memory_request="48Gi",
        memory_limit="96Gi",
        gpu_count=1,
        gpu_memory_utilization=0.85,
        max_model_len=CONTEXT_16K,
        tensor_parallel_size=1,
        min_weight_bytes=20 * _GIB,
        group="by-size",
    ),
    DeploymentProfile(
        key="context-small",
        label="Context · Small (32K)",
        description="Document Q&A and multi-file coding sessions. Trades some VRAM for a 32K KV cache.",
        good_for="Models with a 32K+ native window",
        band="32K",
        cpu_request="4",
        cpu_limit="12",
        memory_request="16Gi",
        memory_limit="32Gi",
        gpu_count=1,
        gpu_memory_utilization=0.45,
        max_model_len=CONTEXT_32K,
        tensor_parallel_size=1,
        group="by-context",
        min_model_context=CONTEXT_32K,
    ),
    DeploymentProfile(
        key="context-medium",
        label="Context · Medium (128K)",
        description="Whole-repository or book-length prompts. Needs most of an 80 GB-class card for KV cache.",
        good_for="128K-window models such as Llama 3.1 and Qwen2.5",
        band="128K",
        cpu_request="8",
        cpu_limit="16",
        memory_request="32Gi",
        memory_limit="64Gi",
        gpu_count=1,
        gpu_memory_utilization=0.65,
        max_model_len=CONTEXT_128K,
        tensor_parallel_size=1,
        group="by-context",
        min_model_context=CONTEXT_128K,
    ),
    DeploymentProfile(
        key="context-large",
        label="Context · Large (256K+)",
        description="Native ~256K windows (Qwen-class). Extending past 256K with YaRN stays in Advanced args.",
        good_for="Models with a 256K+ native window",
        band="256K+",
        cpu_request="8",
        cpu_limit="24",
        memory_request="48Gi",
        memory_limit="96Gi",
        gpu_count=1,
        gpu_memory_utilization=0.85,
        max_model_len=CONTEXT_256K,
        tensor_parallel_size=1,
        group="by-context",
        min_model_context=CONTEXT_256K,
    ),
)

# Legacy key aliases so stored InferenceDeployment.deployment_profile values resolve.
_PROFILE_ALIASES: Dict[str, str] = {
    "context-32k": "context-small",
    "context-128k": "context-medium",
    "context-200k": "context-large",
}

PROFILES_BY_KEY = {p.key: p for p in PROFILES}
for _alias, _canonical in _PROFILE_ALIASES.items():
    if _canonical in PROFILES_BY_KEY:
        PROFILES_BY_KEY[_alias] = PROFILES_BY_KEY[_canonical]

_EMBED_HINTS = (
    "bert",
    "bge",
    "gte",
    "e5",
    "minilm",
    "embedding",
    "embed",
    "rerank",
)

# Size-like name hints only (not family names like "qwen3" — those include tiny models).
_LARGE_SIZE_HINTS = (
    "70b",
    "72b",
    "120b",
    "405b",
)


def effective_max_model_len(
    profile: DeploymentProfile,
    model_context: Optional[int] = None,
) -> int:
    """Profile context clamped to the model's native window when known."""
    if model_context and model_context > 0:
        return min(profile.max_model_len, int(model_context))
    return profile.max_model_len


def extra_args_for_profile(
    profile: DeploymentProfile,
    model_context: Optional[int] = None,
) -> str:
    parts = [
        f"--max-model-len {effective_max_model_len(profile, model_context)}",
        f"--tensor-parallel-size {profile.tensor_parallel_size}",
    ]
    if profile.gpu_count > 0 and profile.gpu_memory_utilization is not None:
        parts.append(f"--gpu-memory-utilization {profile.gpu_memory_utilization:.2f}")
    else:
        parts.append("--disable-custom-all-reduce")
    return " ".join(parts)


def parse_gpu_memory_utilization(extra_args: Optional[str]) -> Optional[float]:
    if not extra_args:
        return None
    match = _UTIL_RE.search(extra_args)
    if not match:
        return None
    try:
        value = float(match.group(1))
    except ValueError:
        return None
    if value < 0 or value > 1:
        return None
    return value


def get_profile(key: Optional[str]) -> Optional[DeploymentProfile]:
    if not key:
        return None
    return PROFILES_BY_KEY.get(key.strip())


def _is_embedding(metadata: Optional[Dict[str, Any]], directory_name: str = "") -> bool:
    blob = " ".join(
        [
            directory_name,
            str((metadata or {}).get("model_type") or ""),
            " ".join(str(a) for a in ((metadata or {}).get("architectures") or [])),
        ]
    ).lower()
    return any(hint in blob for hint in _EMBED_HINTS)


def _looks_large_by_name(directory_name: str = "") -> bool:
    blob = (directory_name or "").lower()
    return any(hint in blob for hint in _LARGE_SIZE_HINTS)


def model_context_from_metadata(metadata: Optional[Dict[str, Any]]) -> Optional[int]:
    raw = (metadata or {}).get("max_position_embeddings")
    try:
        value = int(raw) if raw is not None else 0
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def recommend_profile(
    metadata: Optional[Dict[str, Any]],
    *,
    directory_name: str = "",
    has_gpu: bool = True,
) -> str:
    """Pick a default profile from verified gallery metadata.

    Size drives the choice; context tiers are an explicit opt-in.
    """
    del has_gpu  # reserved; gallery profiles are GPU-only
    weight_bytes = int((metadata or {}).get("weight_bytes") or 0)
    if _is_embedding(metadata, directory_name):
        return "embedding-small"
    if _looks_large_by_name(directory_name) or (weight_bytes and weight_bytes >= 20 * _GIB):
        return "chat-large"
    if weight_bytes and weight_bytes >= 8 * _GIB:
        return "chat-medium"
    return "chat-small"


def profile_fit(
    profile: DeploymentProfile,
    *,
    gpu_free_mib: Optional[int],
    gpu_total_mib: Optional[int],
    committed_utilization: float,
    model_context: Optional[int] = None,
) -> Tuple[bool, Optional[str]]:
    if (
        profile.min_model_context
        and model_context
        and model_context < profile.min_model_context
    ):
        return (
            False,
            f"Model's native context is {model_context:,} tokens; "
            f"this profile needs at least {profile.min_model_context:,}",
        )
    if profile.gpu_count <= 0:
        return True, None
    if gpu_total_mib is not None and gpu_total_mib <= 0:
        return False, "No GPU memory reported on this card"
    util = profile.gpu_memory_utilization or 0.0
    if committed_utilization + util > COMMITTED_UTILIZATION_SOFT_CAP:
        return (
            False,
            f"Committed GPU utilization would be {committed_utilization + util:.2f} "
            f"(soft cap {COMMITTED_UTILIZATION_SOFT_CAP:.2f})",
        )
    if gpu_free_mib is not None and gpu_total_mib:
        needed = int(util * gpu_total_mib)
        if needed > gpu_free_mib:
            return False, f"Needs about {needed} MiB free; card has {gpu_free_mib} MiB free"
    return True, None


def apply_profile_defaults(
    *,
    profile: DeploymentProfile,
    cpu_request: Optional[str],
    cpu_limit: Optional[str],
    memory_request: Optional[str],
    memory_limit: Optional[str],
    gpu_count: Optional[int],
    extra_args: Optional[str],
    model_context: Optional[int] = None,
) -> Dict[str, Any]:
    """Fill schema-default / empty request fields from the profile."""

    def pick_str(current: Optional[str], schema_default: str, profile_value: str) -> str:
        if current is None or str(current).strip() == "" or current == schema_default:
            return profile_value
        return current

    extra = (extra_args or "").strip()
    gpu = profile.gpu_count if gpu_count is None else gpu_count
    if extra == "" and gpu_count in (None, 1) and profile.gpu_count != 1:
        gpu = profile.gpu_count
    return {
        "cpu_request": pick_str(cpu_request, "2", profile.cpu_request),
        "cpu_limit": pick_str(cpu_limit, "10", profile.cpu_limit),
        "memory_request": pick_str(memory_request, "6Gi", profile.memory_request),
        "memory_limit": pick_str(memory_limit, "20Gi", profile.memory_limit),
        "gpu_count": gpu,
        "extra_args": extra or extra_args_for_profile(profile, model_context),
    }


def profiles_payload(
    *,
    recommended: str,
    gpu_free_mib: Optional[int] = None,
    gpu_total_mib: Optional[int] = None,
    committed_utilization: float = 0.0,
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    model_context = model_context_from_metadata(metadata)
    items: List[Dict[str, Any]] = []
    for profile in PROFILES:
        available, reason = profile_fit(
            profile,
            gpu_free_mib=gpu_free_mib,
            gpu_total_mib=gpu_total_mib,
            committed_utilization=committed_utilization,
            model_context=model_context,
        )
        effective_len = effective_max_model_len(profile, model_context)
        items.append({
            "key": profile.key,
            "label": profile.label,
            "description": profile.description,
            "good_for": profile.good_for,
            "band": profile.band,
            "group": profile.group,
            "cpu_request": profile.cpu_request,
            "cpu_limit": profile.cpu_limit,
            "memory_request": profile.memory_request,
            "memory_limit": profile.memory_limit,
            "gpu_count": profile.gpu_count,
            "gpu_memory_utilization": profile.gpu_memory_utilization,
            "max_model_len": profile.max_model_len,
            "effective_max_model_len": effective_len,
            "context_capped": effective_len < profile.max_model_len,
            "tensor_parallel_size": profile.tensor_parallel_size,
            "extra_args": extra_args_for_profile(profile, model_context),
            "available": available,
            "unavailable_reason": None if available else reason,
            "recommended": profile.key == recommended,
        })
    return {
        "profiles": items,
        "recommended": recommended,
        "committed_utilization": committed_utilization,
        "model_context": model_context,
        "metadata": metadata or {},
    }


GALLERY_VRAM_HEADROOM = 1.2
GALLERY_VRAM_TIGHT_RATIO = 0.55


def gallery_vram_fit(
    weight_bytes: Optional[int],
    *,
    gpu_free_mib: Optional[int] = None,
    gpu_total_mib: Optional[int] = None,
) -> Dict[str, Any]:
    """Card-level VRAM fit from staged weight size (no extra profile pick).

    Estimate = ``weight_bytes * 1.2``. Compared to the selected node's largest
    free card using the same soft-cap as ``profile_fit``.
    """
    if not weight_bytes or weight_bytes <= 0:
        return {
            "status": "unknown",
            "reason": "Model size is not known yet",
            "estimated_vram_bytes": None,
        }
    estimated = int(weight_bytes * GALLERY_VRAM_HEADROOM)
    if gpu_total_mib is None or gpu_total_mib <= 0:
        return {
            "status": "unknown",
            "reason": "No GPU memory reported on this node",
            "estimated_vram_bytes": estimated,
        }
    estimated_mib = estimated / (1024 ** 2)
    util = estimated_mib / gpu_total_mib
    if util > COMMITTED_UTILIZATION_SOFT_CAP:
        return {
            "status": "no_fit",
            "reason": (
                f"Would use about {util:.0%} of the card "
                f"(soft cap {COMMITTED_UTILIZATION_SOFT_CAP:.0%})"
            ),
            "estimated_vram_bytes": estimated,
        }
    if gpu_free_mib is not None and estimated_mib > gpu_free_mib:
        return {
            "status": "no_fit",
            "reason": (
                f"Needs about {int(estimated_mib)} MiB free; "
                f"card has {gpu_free_mib} MiB free"
            ),
            "estimated_vram_bytes": estimated,
        }
    tight = util >= GALLERY_VRAM_TIGHT_RATIO or (
        gpu_free_mib is not None and estimated_mib > 0.7 * gpu_free_mib
    )
    if tight:
        return {
            "status": "tight",
            "reason": f"Would use about {util:.0%} of the card",
            "estimated_vram_bytes": estimated,
        }
    return {
        "status": "fits",
        "reason": f"About {util:.0%} of the card after runtime headroom",
        "estimated_vram_bytes": estimated,
    }


def pick_best_gpu_memory(
    devices: Sequence[Any],
) -> Tuple[Optional[int], Optional[int]]:
    """Largest-free card: (free_mib, total_mib)."""
    best_free: Optional[int] = None
    best_total: Optional[int] = None
    for device in devices or []:
        if isinstance(device, dict):
            free = device.get("memory_free_mib")
            total = device.get("memory_total_mib")
        else:
            free = getattr(device, "memory_free_mib", None)
            total = getattr(device, "memory_total_mib", None)
        try:
            free_n = int(free) if free is not None else None
            total_n = int(total) if total is not None else None
        except (TypeError, ValueError):
            continue
        if total_n is None or total_n <= 0:
            continue
        if best_free is None or (free_n or 0) > (best_free or 0):
            best_free = free_n
            best_total = total_n
    return best_free, best_total


def committed_utilization_for_uuid(
    rows: Sequence[Any],
    gpu_uuid: Optional[str],
) -> float:
    if not gpu_uuid:
        return 0.0
    total = 0.0
    for row in rows:
        if getattr(row, "gpu_device_uuid", None) != gpu_uuid:
            continue
        if getattr(row, "status", "") in ("failed", "stopped", "deleting"):
            continue
        util = parse_gpu_memory_utilization(getattr(row, "extra_args", None))
        if util is None:
            profile = get_profile(getattr(row, "deployment_profile", None))
            util = profile.gpu_memory_utilization if profile else None
        if util:
            total += util
    return round(total, 4)
