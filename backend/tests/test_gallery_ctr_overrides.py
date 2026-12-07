"""PlatformSettings overrides for gallery ctr / vLLM-check Jobs."""
import pytest

from app.config import settings
from app.services import platform_settings_service as ps
from app.services.model_gallery_service import resolve_gallery_vllm_source_image


def test_update_settings_gallery_ctr_fields(db):
    ps.update_settings(
        db,
        default_namespace="platform",
        gallery_ctr_image="custom-ctr:1",
        gallery_ctr_image_pull_policy="Never",
        gallery_vllm_source_image="custom-vllm:gpu",
        gallery_vllm_cpu_source_image="custom-vllm:cpu",
    )
    overrides = ps.get_gallery_ctr_job_overrides(db)
    assert overrides["image"] == "custom-ctr:1"
    assert overrides["image_pull_policy"] == "Never"
    assert overrides["vllm_source_image"] == "custom-vllm:gpu"
    assert overrides["vllm_cpu_source_image"] == "custom-vllm:cpu"

    resp = ps.settings_to_response(ps.get_or_create_settings(db))
    assert resp["gallery_ctr_image"] == "custom-ctr:1"
    assert resp["gallery_ctr_image_pull_policy"] == "Never"
    assert resp["gallery_vllm_source_image"] == "custom-vllm:gpu"
    assert resp["gallery_vllm_cpu_source_image"] == "custom-vllm:cpu"
    assert resp["gallery_ctr_default_image"] == settings.gallery_ctr_image
    assert resp["gallery_vllm_default_source_image"] == settings.gallery_vllm_source_image
    assert resp["gallery_vllm_default_cpu_source_image"] == settings.gallery_vllm_cpu_source_image

    # Clear with empty strings
    ps.update_settings(
        db,
        default_namespace="platform",
        gallery_ctr_image="",
        gallery_ctr_image_pull_policy="",
        gallery_vllm_source_image="",
        gallery_vllm_cpu_source_image="",
    )
    overrides2 = ps.get_gallery_ctr_job_overrides(db)
    assert overrides2["image"] is None
    assert overrides2["image_pull_policy"] is None
    assert overrides2["vllm_source_image"] is None
    assert overrides2["vllm_cpu_source_image"] is None


def test_invalid_gallery_ctr_pull_policy_raises(db):
    with pytest.raises(ValueError, match="gallery_ctr_image_pull_policy"):
        ps.update_settings(
            db,
            default_namespace="platform",
            gallery_ctr_image_pull_policy="Sometimes",
        )


def test_resolve_gallery_vllm_source_image_prefers_platform_settings(db):
    ps.update_settings(
        db,
        default_namespace="platform",
        gallery_vllm_source_image="override-gpu:latest",
        gallery_vllm_cpu_source_image="override-cpu:latest",
    )
    assert resolve_gallery_vllm_source_image(1, db=db) == "override-gpu:latest"
    assert resolve_gallery_vllm_source_image(0, db=db) == "override-cpu:latest"

    # Without db, still uses config defaults
    assert resolve_gallery_vllm_source_image(1) == settings.gallery_vllm_source_image
    assert "cpu" in resolve_gallery_vllm_source_image(0).lower() or resolve_gallery_vllm_source_image(
        0
    ) == settings.gallery_vllm_cpu_source_image
