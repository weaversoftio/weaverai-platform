"""App deploy history: record_event, event capture on lifecycle actions, admin-only endpoint."""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import models
from app.api import component_helpers
from app.main import app as fastapi_app
from app.services import app_history_service, auth_service, installation_service


@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


def _headers(db, *, role=None, username=None):
    q = db.query(models.User)
    if username:
        user = q.filter(models.User.username == username).first()
    else:
        r = db.query(models.Role).filter(models.Role.name == role).first()
        user = q.filter(models.User.role_id == r.id).first()
    assert user is not None
    token, _ = auth_service.create_access_token(db, user_id=user.id)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def admin_headers(db):
    return _headers(db, role="admin")


@pytest.fixture
def apppilot_headers(db):
    return _headers(db, username="svc-apppilot")


@pytest.fixture
def viewer_headers(db):
    role = db.query(models.Role).filter(models.Role.name == "viewer").first()
    user = models.User(username="hist-viewer", password_hash="x", role_id=role.id, is_active=True)
    db.add(user)
    db.commit()
    token, _ = auth_service.create_access_token(db, user_id=user.id)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def fake_cluster(monkeypatch):
    monkeypatch.setattr(
        component_helpers, "get_current_cluster_info", lambda db: {"api_url": "https://k", "token": "t"}
    )


def _events(db, name):
    db.expire_all()
    return app_history_service.list_events(db, name)


def test_record_event_swallows_errors():
    class Boom:
        rolled = False

        def add(self, _):
            raise RuntimeError("db down")

        def rollback(self):
            Boom.rolled = True

    assert app_history_service.record_event(Boom(), app_name="x", kind="component", action="install") is None
    assert Boom.rolled


def test_record_event_swallows_commit_and_rollback_errors():
    class Worse:
        def add(self, _):
            pass

        def commit(self):
            raise RuntimeError("commit")

        def rollback(self):
            raise RuntimeError("rollback")

    assert app_history_service.record_event(Worse(), app_name="x", kind="component", action="install") is None


def test_list_events_newest_first_and_limit(db):
    base = dt.datetime(2026, 1, 1)
    for i in range(3):
        db.add(models.AppDeployEvent(
            app_name="ordered", kind="component", action="restart", actor=f"u{i}",
            actor_role="admin", via="ui", created_at=base + dt.timedelta(minutes=i),
        ))
    db.add(models.AppDeployEvent(app_name="other", kind="component", action="restart", actor="z",
                                 actor_role="admin", via="ui"))
    db.commit()
    got = app_history_service.list_events(db, "ordered", limit=2)
    assert [e.actor for e in got] == ["u2", "u1"]


def test_history_endpoint_shape_and_admin_only(client, db, admin_headers, viewer_headers, apppilot_headers):
    app_history_service.record_event(
        db, app_name="demo", kind="component", action="install",
        actor={"actor": "alice", "actor_role": "admin", "via": "ui"},
        image_repo="r/demo", image_tag="v1", chart_version="1.2.3",
    )
    app_history_service.record_event(
        db, app_name="demo", kind="component", action="restart",
        actor={"actor": "alice", "actor_role": "admin", "via": "ui"},
    )
    r = client.get("/api/components/demo/history?limit=10", headers=admin_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["app_name"] == "demo"
    assert [e["action"] for e in body["events"]] == ["restart", "install"]
    first = body["events"][1]
    assert first["image_repo"] == "r/demo" and first["image_tag"] == "v1" and first["chart_version"] == "1.2.3"
    assert set(first) == {"id", "app_name", "kind", "action", "actor", "actor_role", "via",
                          "image_repo", "image_tag", "chart_version", "created_at"}

    assert client.get("/api/components/demo/history", headers=viewer_headers).status_code == 403
    assert client.get("/api/components/demo/history", headers=apppilot_headers).status_code == 403
    assert client.get("/api/components/demo/history").status_code == 401


def test_uninstall_records_event(client, db, admin_headers, fake_cluster, monkeypatch):
    monkeypatch.setattr(component_helpers.component_service, "uninstall_component",
                        lambda **kw: (True, "ok"))
    r = client.post("/api/common-bs/components/pg/uninstall", headers=admin_headers, json={})
    assert r.status_code == 200, r.text
    ev = _events(db, "pg")
    assert len(ev) == 1
    assert (ev[0].action, ev[0].kind, ev[0].actor_role, ev[0].via) == ("uninstall", "common-bs", "admin", "ui")


def test_failed_uninstall_records_nothing(client, db, admin_headers, fake_cluster, monkeypatch):
    monkeypatch.setattr(component_helpers.component_service, "uninstall_component",
                        lambda **kw: (False, "bad"))
    client.post("/api/components/failing/uninstall", headers=admin_headers, json={})
    assert _events(db, "failing") == []


def test_restart_records_event(client, db, admin_headers, fake_cluster, monkeypatch):
    monkeypatch.setattr(component_helpers, "get_component_deployment_info", lambda db, n: {"namespace": "ns"})
    monkeypatch.setattr(component_helpers, "_create_kubeconfig", lambda *a: "/dev/null")
    meta = SimpleNamespace(name="web", labels={"app": "web"})
    import kubernetes.client as kc
    monkeypatch.setattr(kc, "AppsV1Api", lambda c: SimpleNamespace(
        list_namespaced_deployment=lambda namespace: SimpleNamespace(items=[SimpleNamespace(metadata=meta)]),
        list_namespaced_stateful_set=lambda namespace: SimpleNamespace(items=[]),
    ))
    import subprocess
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stderr=""))
    r = client.post("/api/gateway/components/web/restart", headers=admin_headers)
    assert r.status_code == 200, r.text
    ev = _events(db, "web")
    assert [(e.action, e.kind) for e in ev] == [("restart", "gateway")]


def test_install_completion_records_event_with_image_vars(db, monkeypatch):
    db.add(models.InfrastructureComponent(name="imgapp", version="2.0.0", status="uninstalled"))
    db.commit()
    monkeypatch.setattr(installation_service, "_install_with_progress", lambda **kw: (True, "ok", None))
    import app.database as database
    monkeypatch.setattr(database, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    installation_service._get_component_lock("imgapp").acquire()
    installation_service._run_installation(
        "imgapp", "https://k", "t",
        {"IMAGE_REPOSITORY": "reg/apps/imgapp", "IMAGE_TAG": "v9", "NAMESPACE": "apps"},
        "components", True, "upgrade", None,
        {"actor": {"actor": "bob", "actor_role": "admin", "via": "mcp"}, "kind": "custom", "action": "upgrade"},
    )
    ev = _events(db, "imgapp")
    assert len(ev) == 1
    e = ev[0]
    assert (e.action, e.kind, e.actor, e.via) == ("upgrade", "custom", "bob", "mcp")
    assert (e.image_repo, e.image_tag, e.chart_version) == ("reg/apps/imgapp", "v9", "2.0.0")


def test_failed_install_records_nothing(db, monkeypatch):
    db.add(models.InfrastructureComponent(name="badapp", version="1", status="uninstalled"))
    db.commit()
    monkeypatch.setattr(installation_service, "_install_with_progress", lambda **kw: (False, "boom", None))
    import app.database as database
    monkeypatch.setattr(database, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    installation_service._get_component_lock("badapp").acquire()
    installation_service._run_installation(
        "badapp", "u", "t", {}, "components", False, "upgrade", None,
        {"actor": {"actor": "bob"}, "kind": "component", "action": "install"},
    )
    assert _events(db, "badapp") == []


def test_install_route_passes_audit_to_start_installation(client, db, admin_headers, fake_cluster, monkeypatch):
    captured = {}

    def fake_start(**kw):
        captured.update(kw)
        return True

    monkeypatch.setattr(installation_service, "start_installation", fake_start)
    monkeypatch.setattr(component_helpers.component_service, "get_component_info", lambda n, t: {"name": n})
    monkeypatch.setattr(component_helpers.component_service, "resolve_component_dir", lambda n, t: None)
    r = client.post("/api/components/someapp/install", headers=admin_headers, json={"variables": {}})
    assert r.status_code == 200, r.text
    a = captured["audit"]
    assert a["kind"] == "component" and a["action"] == "install"
    assert a["actor"]["actor_role"] == "admin"


def test_apppilot_uninstall_attribution(client, db, apppilot_headers, fake_cluster, monkeypatch,
                                         catalog_root, generic_app_chart):
    r = client.post("/api/apppilot/apps/hist-pilot/scaffold", headers=apppilot_headers, json={})
    assert r.status_code == 200, r.text
    monkeypatch.setattr(component_helpers.component_service, "uninstall_component",
                        lambda **kw: (True, "ok"))
    r = client.post("/api/apppilot/apps/hist-pilot/uninstall", headers=apppilot_headers)
    assert r.status_code == 200, r.text
    ev = _events(db, "hist-pilot")
    assert len(ev) == 1
    assert (ev[0].action, ev[0].kind, ev[0].actor, ev[0].actor_role, ev[0].via) == (
        "uninstall", "custom", "svc-apppilot", "apppilot", "apppilot")


def test_apppilot_install_passes_actor(client, db, apppilot_headers, fake_cluster, monkeypatch,
                                        catalog_root, generic_app_chart):
    client.post("/api/apppilot/apps/hist-pilot2/scaffold", headers=apppilot_headers, json={})
    captured = {}
    monkeypatch.setattr(installation_service, "start_installation",
                        lambda **kw: captured.update(kw) or True)
    monkeypatch.setattr(component_helpers.component_service, "get_component_info", lambda n, t: {"name": n})
    r = client.post("/api/apppilot/apps/hist-pilot2/install", headers=apppilot_headers,
                    json={"variables": {"IMAGE_TAG": "v3"}})
    assert r.status_code == 200, r.text
    a = captured["audit"]
    assert a["kind"] == "custom"
    assert a["actor"] == {"actor": "svc-apppilot", "actor_role": "apppilot", "via": "apppilot"}
