"""Tests for gallery deployment profiles."""
from __future__ import annotations

from types import SimpleNamespace

from app.services.deployment_profiles import (
    COMMITTED_UTILIZATION_SOFT_CAP,
    CONTEXT_128K,
    CONTEXT_256K,
    CONTEXT_32K,
    PROFILES,
    apply_profile_defaults,
    committed_utilization_for_uuid,
    effective_max_model_len,
    extra_args_for_profile,
    gallery_vram_fit,
    get_profile,
    profile_fit,
    profiles_payload,
    recommend_profile,
)


def test_recommend_embedding_from_name():
    assert recommend_profile({"weight_bytes": 500_000_000}, directory_name="bge-m3") == "embedding-small"


def test_recommend_large_from_size():
    assert recommend_profile({"weight_bytes": 30 * 1024 ** 3}, directory_name="llama") == "chat-large"


def test_recommend_large_from_size_hint_not_family_name():
    # Family name alone must not force large (qwen3-0.6b is small).
    assert (
        recommend_profile({"weight_bytes": 1 * 1024 ** 3}, directory_name="qwen3-0.6b")
        == "chat-small"
    )
    assert (
        recommend_profile({"weight_bytes": 5 * 1024 ** 3}, directory_name="llama-70b")
        == "chat-large"
    )


def test_recommend_without_gpu_still_picks_size_tier():
    assert recommend_profile({}, has_gpu=False) == "chat-small"


def test_recommend_size_bands():
    assert recommend_profile({"weight_bytes": 4 * 1024 ** 3}) == "chat-small"
    assert recommend_profile({"weight_bytes": 12 * 1024 ** 3}) == "chat-medium"
    assert recommend_profile({"weight_bytes": 25 * 1024 ** 3}) == "chat-large"


def test_apply_profile_fills_schema_defaults():
    profile = get_profile("chat-medium")
    assert profile is not None
    filled = apply_profile_defaults(
        profile=profile,
        cpu_request="2",
        cpu_limit="10",
        memory_request="6Gi",
        memory_limit="20Gi",
        gpu_count=1,
        extra_args=None,
    )
    assert filled["cpu_request"] == profile.cpu_request
    assert filled["memory_limit"] == profile.memory_limit
    assert "--gpu-memory-utilization" in filled["extra_args"]


def test_apply_profile_keeps_explicit_overrides():
    profile = get_profile("chat-small")
    assert profile is not None
    filled = apply_profile_defaults(
        profile=profile,
        cpu_request="16",
        cpu_limit="32",
        memory_request="64Gi",
        memory_limit="128Gi",
        gpu_count=1,
        extra_args="--max-model-len 2048",
    )
    assert filled["cpu_request"] == "16"
    assert filled["extra_args"] == "--max-model-len 2048"


def test_committed_utilization_sums_pinned_rows():
    rows = [
        SimpleNamespace(
            gpu_device_uuid="GPU-a",
            status="running",
            extra_args="--gpu-memory-utilization 0.15",
            deployment_profile=None,
        ),
        SimpleNamespace(
            gpu_device_uuid="GPU-a",
            status="failed",
            extra_args="--gpu-memory-utilization 0.90",
            deployment_profile=None,
        ),
        SimpleNamespace(
            gpu_device_uuid="GPU-b",
            status="running",
            extra_args="--gpu-memory-utilization 0.40",
            deployment_profile=None,
        ),
    ]
    assert committed_utilization_for_uuid(rows, "GPU-a") == 0.15


def test_profile_fit_soft_cap():
    profile = get_profile("chat-large")
    assert profile is not None
    available, reason = profile_fit(
        profile,
        gpu_free_mib=80_000,
        gpu_total_mib=80_000,
        committed_utilization=0.10,
    )
    assert available is False
    assert reason is not None
    assert "0.90" in reason


def test_large_tiers_use_085_and_soft_cap_090():
    assert COMMITTED_UTILIZATION_SOFT_CAP == 0.90
    assert get_profile("chat-large").gpu_memory_utilization == 0.85
    assert get_profile("context-large").gpu_memory_utilization == 0.85
    for profile in PROFILES:
        if profile.gpu_memory_utilization is not None:
            assert profile.gpu_memory_utilization <= COMMITTED_UTILIZATION_SOFT_CAP


def test_context_tiers_sml_and_aliases():
    tiers = {p.key: p for p in PROFILES if p.group == "by-context"}
    assert set(tiers) == {"context-small", "context-medium", "context-large"}
    assert tiers["context-small"].max_model_len == CONTEXT_32K
    assert tiers["context-medium"].max_model_len == CONTEXT_128K
    assert tiers["context-large"].max_model_len == CONTEXT_256K
    assert get_profile("context-32k") is tiers["context-small"]
    assert get_profile("context-128k") is tiers["context-medium"]
    assert get_profile("context-200k") is tiers["context-large"]
    ok, _ = profile_fit(
        tiers["context-large"],
        gpu_free_mib=80_000,
        gpu_total_mib=80_000,
        committed_utilization=0.0,
        model_context=CONTEXT_256K,
    )
    assert ok is True


def test_long_context_tier_unavailable_when_model_window_is_smaller():
    profile = get_profile("context-medium")
    assert profile is not None
    ok, reason = profile_fit(
        profile,
        gpu_free_mib=None,
        gpu_total_mib=None,
        committed_utilization=0.0,
        model_context=32_768,
    )
    assert ok is False
    assert reason is not None
    assert "32,768" in reason and "131,072" in reason


def test_context_is_clamped_to_model_window():
    profile = get_profile("chat-small")
    assert profile is not None
    assert effective_max_model_len(profile, 2048) == 2048
    assert effective_max_model_len(profile, None) == profile.max_model_len
    assert effective_max_model_len(profile, 1_000_000) == profile.max_model_len
    assert "--max-model-len 2048" in extra_args_for_profile(profile, 2048)
    filled = apply_profile_defaults(
        profile=profile,
        cpu_request=None,
        cpu_limit=None,
        memory_request=None,
        memory_limit=None,
        gpu_count=None,
        extra_args=None,
        model_context=2048,
    )
    assert "--max-model-len 2048" in filled["extra_args"]


def test_profiles_payload_reports_clamp_and_model_context():
    payload = profiles_payload(
        recommended="chat-small",
        metadata={"max_position_embeddings": 32_768, "weight_bytes": 1},
    )
    assert payload["model_context"] == 32_768
    by_key = {p["key"]: p for p in payload["profiles"]}
    assert by_key["chat-small"]["effective_max_model_len"] == 8192
    assert by_key["chat-small"]["context_capped"] is False
    assert by_key["context-small"]["available"] is True
    assert by_key["context-small"]["effective_max_model_len"] == CONTEXT_32K
    assert by_key["context-medium"]["available"] is False
    assert by_key["context-medium"]["effective_max_model_len"] == 32_768
    assert by_key["context-medium"]["context_capped"] is True
    assert "--max-model-len 32768" in by_key["context-medium"]["extra_args"]
    assert by_key["chat-small"]["recommended"] is True
    assert by_key["chat-small"]["group"] == "by-size"
    assert by_key["context-large"]["group"] == "by-context"


def test_gallery_vram_fit_unknown_without_size_or_gpu():
    assert gallery_vram_fit(None, gpu_free_mib=8000, gpu_total_mib=16000)["status"] == "unknown"
    assert gallery_vram_fit(4 * 1024 ** 3, gpu_total_mib=None)["status"] == "unknown"


def test_gallery_vram_fit_no_fit_over_soft_cap():
    # 80 GiB weights * 1.2 headroom on a 40 GiB card
    result = gallery_vram_fit(80 * 1024 ** 3, gpu_free_mib=40 * 1024, gpu_total_mib=40 * 1024)
    assert result["status"] == "no_fit"


def test_gallery_vram_fit_fits_small_model():
    result = gallery_vram_fit(2 * 1024 ** 3, gpu_free_mib=20 * 1024, gpu_total_mib=24 * 1024)
    assert result["status"] == "fits"
    assert result["estimated_vram_bytes"] == int(2 * 1024 ** 3 * 1.2)


def test_recommendation_stays_size_based_for_long_context_models():
    # A 7B model with a 128K native window still gets a size tier by default;
    # context tiers are an explicit user choice.
    assert (
        recommend_profile(
            {"weight_bytes": 15 * 1024 ** 3, "max_position_embeddings": CONTEXT_128K},
            directory_name="qwen25-7b-instruct",
        )
        == "chat-medium"
    )
