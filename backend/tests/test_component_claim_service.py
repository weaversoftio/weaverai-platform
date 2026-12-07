from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services import component_claim_service


def _completed_row(**kwargs):
    row = SimpleNamespace(
        name="nyxus",
        installation_state="completed",
        installed_at=datetime.utcnow(),
        namespace="nyxus",
        ui_httproute_name="nyxus-route",
        version="0.7.0",
        installation_started_at=datetime.utcnow(),
        installation_logs="",
    )
    for key, value in kwargs.items():
        setattr(row, key, value)
    return row


def _db(row):
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = row
    return db


def test_completed_claim_is_noop_when_namespace_and_route_match():
    existing = _completed_row(namespace="nyxus", ui_httproute_name="nyxus-route")
    db = _db(existing)
    with patch.object(
        component_claim_service.component_service,
        "get_component_info",
        return_value={"version": "0.7.0"},
    ), patch.object(
        component_claim_service.component_service,
        "resolve_component_dir",
    ) as resolve, patch.object(
        component_claim_service, "_detect_release_names_from_pipeline", return_value=["nyxus"]
    ), patch.object(
        component_claim_service, "_list_helm_releases"
    ) as list_releases:
        resolve.return_value.exists.return_value = True
        out = component_claim_service.claim_existing_release(
            db,
            "nyxus",
            namespace="nyxus",
            helm_release_names=["nyxus"],
            main_ui_route="nyxus-route",
            cluster_api_url="https://k",
            cluster_token="t",
        )
    assert out is existing
    list_releases.assert_not_called()


def test_completed_claim_reclaims_when_namespace_changes():
    existing = _completed_row(namespace="nyxus-old", ui_httproute_name="nyxus-old-route")
    db = _db(existing)
    fake_dir = MagicMock()
    fake_dir.exists.return_value = True
    with patch.object(
        component_claim_service.component_service,
        "get_component_info",
        return_value={"version": "0.7.0", "description": "Nyxus"},
    ), patch.object(
        component_claim_service.component_service,
        "resolve_component_dir",
        return_value=fake_dir,
    ), patch.object(
        component_claim_service, "_list_helm_releases", return_value={"nyxus"}
    ), patch.object(
        component_claim_service, "parse_pipeline_yaml", return_value={"has_ui": True}
    ), patch.object(
        component_claim_service, "discover_catalog_httproutes", return_value=[]
    ), patch(
        "kubernetes.client.ApiClient"
    ), patch(
        "kubernetes.client.Configuration"
    ), patch(
        "app.services.httproute_service.read_httproute_hostname_from_cluster",
        return_value=("nyxus.platform.example.com", None, None),
    ):
        out = component_claim_service.claim_existing_release(
            db,
            "nyxus",
            namespace="nyxus",
            helm_release_names=["nyxus"],
            main_ui_route="nyxus-route",
            cluster_api_url="https://k",
            cluster_token="t",
        )
    assert out is existing
    assert existing.namespace == "nyxus"
    assert existing.ui_httproute_name == "nyxus-route"
    assert existing.httproute_hostname == "nyxus.platform.example.com"
    db.commit.assert_called()
