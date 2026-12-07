"""App volumes (PVCs): listing, unused-leftover detection, guarded delete, admin-only routes."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient
from kubernetes.client.rest import ApiException

from app import models
from app.main import app as fastapi_app
from app.services import auth_service, storage_service as svc


def _pvc(name, ns="platform", release="n8n", size="10Gi", labels=True):
    return NS(
        metadata=NS(
            name=name,
            namespace=ns,
            labels={svc.INSTANCE_LABEL: release} if labels else {},
            creation_timestamp=datetime(2026, 10, 1, tzinfo=timezone.utc),
        ),
        spec=NS(resources=NS(requests={"storage": size}), storage_class_name="mayastor"),
        status=NS(phase="Bound"),
    )


def _pod(name, claims, ns="platform", phase="Running"):
    return NS(
        metadata=NS(name=name, namespace=ns),
        status=NS(phase=phase),
        spec=NS(volumes=[NS(persistent_volume_claim=NS(claim_name=c)) for c in claims] + [NS(persistent_volume_claim=None)]),
    )


class FakeV1:
    def __init__(self, pvcs, pods=()):
        self.pvcs, self.pods = list(pvcs), list(pods)
        self.deleted = []
        self.api_client = object()

    def list_namespaced_persistent_volume_claim(self, namespace, label_selector):
        key, value = label_selector.split("=")
        return NS(items=[p for p in self.pvcs if p.metadata.namespace == namespace and p.metadata.labels.get(key) == value])

    def list_persistent_volume_claim_for_all_namespaces(self, label_selector):
        return NS(items=[p for p in self.pvcs if label_selector in p.metadata.labels])

    def list_namespaced_pod(self, namespace):
        return NS(items=[p for p in self.pods if p.metadata.namespace == namespace])

    def list_pod_for_all_namespaces(self):
        return NS(items=self.pods)

    def read_namespaced_persistent_volume_claim(self, name, namespace):
        for p in self.pvcs:
            if p.metadata.name == name and p.metadata.namespace == namespace:
                return p
        raise ApiException(status=404, reason="Not Found")

    def delete_namespaced_persistent_volume_claim(self, name, namespace):
        self.deleted.append((namespace, name))


@pytest.fixture
def fake(monkeypatch):
    holder = {}

    def install(v1, releases=()):
        holder["v1"] = v1
        monkeypatch.setattr(svc, "_core_api", lambda db: v1)
        monkeypatch.setattr(svc, "get_installed_releases", lambda api_client, ns: frozenset(releases))
        monkeypatch.setattr(svc, "app_release_and_namespace", lambda db, name: ("n8n", "platform"))
        return v1

    return install


def test_lists_an_apps_volumes_with_the_pods_that_mount_them(db, fake):
    fake(FakeV1(
        [_pvc("data-n8n"), _pvc("data-n8n-postgresql-0"), _pvc("other", release="x")],
        [_pod("n8n-0", ["data-n8n"])],
    ))
    result = svc.list_app_volumes(db, "n8n")
    assert [v["name"] for v in result["volumes"]] == ["data-n8n", "data-n8n-postgresql-0"]
    first = result["volumes"][0]
    assert first["size"] == "10Gi" and first["in_use_by"] == ["n8n-0"] and first["storage_class"] == "mayastor"
    assert result["volumes"][1]["in_use_by"] == []


def test_ended_pods_do_not_count_as_users(db, fake):
    fake(FakeV1([_pvc("data")], [_pod("job", ["data"], phase="Succeeded")]))
    assert svc.list_app_volumes(db, "n8n")["volumes"][0]["in_use_by"] == []


def test_unused_volumes_skip_installed_releases_and_mounted_volumes(db, fake):
    fake(
        FakeV1(
            [
                _pvc("left-over", release="gone"),
                _pvc("alive", release="live"),
                _pvc("mounted", release="gone"),
                _pvc("no-label", labels=False),
            ],
            [_pod("p", ["mounted"])],
        ),
        releases={"live"},
    )
    assert [v["name"] for v in svc.list_unused_volumes(db)] == ["left-over"]


def test_delete_refuses_mounted_volumes_and_unlabeled_ones(db, fake):
    v1 = fake(FakeV1([_pvc("mounted"), _pvc("plain", labels=False)], [_pod("p", ["mounted"])]))
    with pytest.raises(svc.StorageError) as busy:
        svc.delete_volume(db, "platform", "mounted")
    assert busy.value.status_code == 409 and "p" in busy.value.detail
    with pytest.raises(svc.StorageError) as plain:
        svc.delete_volume(db, "platform", "plain")
    assert plain.value.status_code == 403
    with pytest.raises(svc.StorageError) as missing:
        svc.delete_volume(db, "platform", "nope")
    assert missing.value.status_code == 404
    assert v1.deleted == []


def test_delete_removes_an_unused_volume(db, fake):
    v1 = fake(FakeV1([_pvc("old")]))
    svc.delete_volume(db, "platform", "old")
    assert v1.deleted == [("platform", "old")]


@pytest.mark.parametrize("namespace,name", [("Bad_NS", "x"), ("platform", "../etc"), ("platform", "UPPER")])
def test_names_are_validated(db, fake, namespace, name):
    fake(FakeV1([]))
    with pytest.raises(svc.StorageError) as err:
        svc.delete_volume(db, namespace, name)
    assert err.value.status_code == 400


def test_no_cluster_connected_is_a_clear_error(db, monkeypatch):
    monkeypatch.setattr(svc, "get_current_cluster_info", lambda db: None)
    with pytest.raises(svc.StorageError) as err:
        svc.list_unused_volumes(db)
    assert err.value.status_code == 503


@pytest.fixture
def client():
    return TestClient(fastapi_app)


def _headers(db, role):
    r = db.query(models.Role).filter(models.Role.name == role).first()
    user = db.query(models.User).filter(models.User.role_id == r.id).first()
    if user is None:
        user = models.User(username=f"storage-{role}", password_hash="x", role_id=r.id, is_active=True)
        db.add(user)
        db.commit()
    token, _ = auth_service.create_access_token(db, user_id=user.id)
    return {"Authorization": f"Bearer {token}"}


def test_routes_are_admin_only(client, db):
    paths = [("get", "/api/storage/apps/n8n"), ("get", "/api/storage/unused"), ("delete", "/api/storage/pvcs/platform/x")]
    for method, path in paths:
        assert getattr(client, method)(path).status_code == 401
        assert getattr(client, method)(path, headers=_headers(db, "viewer")).status_code == 403


def test_routes_work_for_admins(client, db, fake):
    v1 = fake(FakeV1([_pvc("data-n8n"), _pvc("left", release="gone")]), releases={"n8n"})
    admin = _headers(db, "admin")
    apps = client.get("/api/storage/apps/n8n", headers=admin).json()
    assert apps["namespace"] == "platform" and [v["name"] for v in apps["volumes"]] == ["data-n8n"]
    assert [v["name"] for v in client.get("/api/storage/unused", headers=admin).json()["volumes"]] == ["left"]
    assert client.delete("/api/storage/pvcs/platform/left", headers=admin).json()["success"] is True
    assert v1.deleted == [("platform", "left")]
    assert client.delete("/api/storage/pvcs/platform/missing", headers=admin).status_code == 404


def test_release_and_namespace_come_from_the_install_record_or_catalog_defaults(db):
    assert svc.app_release_and_namespace(db, "N8N ")[0] == "n8n"
    db.add(models.InfrastructureComponent(name="storage-probe-app", version="1.0.0", namespace="custom-ns", status="installed"))
    db.commit()
    try:
        assert svc.app_release_and_namespace(db, "storage-probe-app") == ("storage-probe-app", "custom-ns")
    finally:
        db.query(models.InfrastructureComponent).filter_by(name="storage-probe-app").delete()
        db.commit()
    with pytest.raises(svc.StorageError):
        svc.app_release_and_namespace(db, "../x")
