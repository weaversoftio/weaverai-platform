"""Tests for component_helpers HTTPRoute / install variable helpers."""

import pytest
from fastapi import HTTPException

from app import schemas
from app.api import component_helpers
from app.api.component_helpers import (
    _httproute_hostname_needs_gateway_default,
    install_component_helper,
)


def test_httproute_hostname_needs_gateway_default_empty_or_placeholder():
    assert _httproute_hostname_needs_gateway_default("") is True
    assert _httproute_hostname_needs_gateway_default("open-webui.example.com") is True


def test_httproute_hostname_needs_gateway_default_custom_host():
    assert _httproute_hostname_needs_gateway_default("open-webui.weaverai.io") is False


def test_install_rejects_out_of_range_variable_before_starting_install(db, tmp_path, monkeypatch):
    """A REPLICAS value outside the pipeline.yaml min/max must 422 before any
    background install is kicked off — the schema guardrail is the whole point."""
    component_dir = tmp_path / "test-comp"
    component_dir.mkdir()
    (component_dir / "pipeline.yaml").write_text(
        "app_name: test-comp\n"
        "has_ui: false\n"
        "vars:\n"
        "  REPLICAS:\n"
        "    type: number\n"
        "    min: 1\n"
        "    max: 10\n"
        "install: []\n"
        "uninstall: []\n"
    )

    monkeypatch.setattr(
        component_helpers,
        "get_current_cluster_info",
        lambda db: {"api_url": "https://cluster.example", "token": "tok"},
    )
    monkeypatch.setattr(
        component_helpers.component_service,
        "get_component_info",
        lambda name, component_type: {"name": name},
    )
    monkeypatch.setattr(
        component_helpers.component_service,
        "resolve_component_dir",
        lambda name, component_type=None: component_dir,
    )

    started = {"called": False}

    def _fake_start_installation(**kwargs):
        started["called"] = True
        return True

    monkeypatch.setattr(component_helpers.installation_service, "start_installation", _fake_start_installation)

    install_request = schemas.ComponentInstallRequest(variables={"REPLICAS": 99})

    with pytest.raises(HTTPException) as exc_info:
        install_component_helper(
            name="test-comp",
            install_request=install_request,
            db=db,
            component_type="components",
        )

    assert exc_info.value.status_code == 422
    assert "REPLICAS" in str(exc_info.value.detail)
    assert started["called"] is False


def _status_info(**extra):
    info = {
        "name": "acmeops",
        "version": "0.1.0",
        "description": "Agent-published app: acmeops",
        "category": "custom",
        "app_name": "acmeops",
        "logo": "logo.png",
    }
    info.update(extra)
    return info


def _patch_status_deps(monkeypatch):
    monkeypatch.setattr(
        component_helpers.component_service,
        "get_component_status",
        lambda db, name, component_type: "installed",
    )
    monkeypatch.setattr(
        component_helpers.component_service,
        "get_component_variables_by_type",
        lambda name, component_type: {"has_ui": True},
    )


def test_status_includes_catalog_metadata_and_catalog_credentials(db, monkeypatch):
    _patch_status_deps(monkeypatch)
    info = _status_info(credentials_url="https://vault.example/item/1")

    out = component_helpers.get_component_status_helper(
        "acmeops", db, "components", lambda name: info
    )

    assert (out.category, out.app_name, out.logo) == ("custom", "acmeops", "logo.png")
    assert out.credentials_url == "https://vault.example/item/1"
    assert out.credentials_url_source == "catalog"


def test_status_without_optional_metadata_keeps_working(db, monkeypatch):
    _patch_status_deps(monkeypatch)
    info = {"name": "bare", "version": "1.0.0"}

    out = component_helpers.get_component_status_helper(
        "bare", db, "components", lambda name: info
    )

    assert out.name == "bare"
    assert out.category is None and out.app_name is None and out.logo is None
    assert out.credentials_url is None and out.credentials_url_source is None


def test_status_helper_resolves_database_category_app(db, monkeypatch):
    """Apps in the database category (e.g. garage) are not in the common-bs
    discovery set; the per-app status lookup must still find them."""
    from app.services import component_service

    monkeypatch.setattr(
        component_service, "check_common_bs_component_installed", lambda *a, **k: False
    )
    result = component_helpers.get_component_status_helper(
        "garage", db, "components", component_service.get_generic_component_info
    )
    assert result.name == "garage"
    assert result.category == "database"
    assert result.status in ("available", "installing", "installed")


def test_get_component_status_common_bs_type_unchanged(db):
    """The explicit common-bs type keeps its common-bs-only lookup."""
    from app.services import component_service

    assert component_service.get_component_status(db, "garage", "common-bs") is None
