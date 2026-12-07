"""Tests for scope resolution and CSI detection."""
from app import models
from app.services import backup_service as bs


def test_resolve_scope_for_inference_deployment(db):
    dep = models.InferenceDeployment(
        name="mistral", model_name="mistralai/Mistral-7B", namespace="inference",
    )
    db.add(dep)
    db.commit()

    scope = bs.resolve_scope(db, "mistral")
    assert scope["namespace"] == "inference"
    assert scope["label_selector"] == "app=mistral"
    assert scope["kind"] == "inference"


def test_resolve_scope_for_installed_component(db):
    comp = models.InfrastructureComponent(
        name="n8n", version="1.0", namespace="platform", status="installed",
    )
    db.add(comp)
    db.commit()

    scope = bs.resolve_scope(db, "n8n")
    assert scope["namespace"] == "platform"
    assert scope["label_selector"] == "app.kubernetes.io/instance=n8n"
    assert scope["kind"] == "app"


def test_resolve_scope_unknown_app_defaults_to_platform(db):
    scope = bs.resolve_scope(db, "mystery")
    assert scope["namespace"] == "platform"
    assert scope["label_selector"] == "app.kubernetes.io/instance=mystery"


# --- CSI detection ----------------------------------------------------------

class FakeCustomApi:
    def __init__(self, items):
        self._items = items
        self.calls = []

    def list_cluster_custom_object(self, group, version, plural):
        self.calls.append((group, version, plural))
        return {"items": self._items}


def test_detect_volume_snapshot_classes_present():
    api = FakeCustomApi([
        {"metadata": {"name": "mayastor-snapshot"}},
        {"metadata": {"name": "csi-hostpath-snapclass"}},
    ])
    names = bs.detect_volume_snapshot_classes(api)
    assert names == ["mayastor-snapshot", "csi-hostpath-snapclass"]
    assert api.calls == [("snapshot.storage.k8s.io", "v1", "volumesnapshotclasses")]


def test_detect_volume_snapshot_classes_absent_returns_empty():
    api = FakeCustomApi([])
    assert bs.detect_volume_snapshot_classes(api) == []


def test_csi_available_helper():
    assert bs.csi_available(FakeCustomApi([{"metadata": {"name": "x"}}])) is True
    assert bs.csi_available(FakeCustomApi([])) is False
