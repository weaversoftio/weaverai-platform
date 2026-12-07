"""API-layer tests for the database-dumps router using FastAPI TestClient.

Auth is overridden and cluster/S3-touching service calls are monkeypatched.
"""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app import models
from app.services import db_dump_service


@pytest.fixture
def client(db, monkeypatch):
    # RBAC middleware is the only auth enforcement left on these routes now
    # (no per-route Depends override needed). Settings.authz_disabled() reads
    # the env live per request, hence monkeypatch.setenv.
    monkeypatch.setenv("WEAVERAI_DISABLE_AUTHZ", "1")
    db.add(models.Cluster(name="dev", api_url="https://k8s.local:6443", token="tok", is_connected=True))
    db.add(models.InfrastructureComponent(
        name="redis", version="7", status="installed", namespace="platform",
        installation_state="completed",
    ))
    db.commit()
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_dumpable_lists_installed(client):
    resp = client.get("/api/database-dumps/dumpable")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert any(d["db_name"] == "redis" and d["engine"] == "redis" for d in body)


def test_list_dumps_empty(client):
    resp = client.get("/api/database-dumps")
    assert resp.status_code == 200
    assert resp.json() == []


def test_get_missing_dump_404(client):
    assert client.get("/api/database-dumps/999").status_code == 404


def test_create_dump_rejects_unknown_db(client):
    resp = client.post("/api/database-dumps", json={"db_name": "no-such-app"})
    assert resp.status_code == 400


def test_create_dump_endpoint(client, db, monkeypatch):
    def fake_start_dump(db, api_url, token, db_name, method="db", target_id=None):
        row = models.DatabaseDump(
            db_name=db_name, method=method, engine="redis", namespace="platform",
            ext="rdb", status="running",
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    monkeypatch.setattr(db_dump_service, "start_dump", fake_start_dump)
    # S3-readiness probe makes a real cluster call; stub it (no cluster in tests).
    from app.services import backup_service
    monkeypatch.setattr(backup_service, "is_s3_ready", lambda api_url, token, **kwargs: (True, "ok"))
    resp = client.post("/api/database-dumps", json={"db_name": "redis"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["db_name"] == "redis"
    assert body["status"] == "running"
    assert body["method"] == "db"


def test_restore_requires_completed_dump(client, db):
    row = models.DatabaseDump(
        db_name="redis", engine="redis", namespace="platform",
        ext="rdb", status="running",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    resp = client.post("/api/database-dumps/restore", json={"dump_id": row.id})
    assert resp.status_code == 409


def test_restore_endpoint(client, db, monkeypatch):
    dump = models.DatabaseDump(
        db_name="redis", engine="redis", namespace="platform", ext="rdb",
        status="completed", object_key="dumps/redis/x.rdb",
    )
    db.add(dump)
    db.commit()
    db.refresh(dump)

    def fake_start_restore(db, api_url, token, dump, target_db=None):
        row = models.DatabaseDumpRestore(
            dump_id=dump.id, db_name=dump.db_name, engine=dump.engine,
            namespace=dump.namespace, status="running",
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    monkeypatch.setattr(db_dump_service, "start_restore", fake_start_restore)
    resp = client.post("/api/database-dumps/restore", json={"dump_id": dump.id})
    assert resp.status_code == 200, resp.text
    assert resp.json()["db_name"] == "redis"


def test_import_dump(client, db, monkeypatch):
    monkeypatch.setattr(db_dump_service, "upload_dump", lambda target, key, data: len(data))
    # use a real (or default) target without hitting S3
    monkeypatch.setattr(
        db_dump_service, "_resolve_target",
        lambda db, tid: models.BackupStorageTarget(
            id=1, name="t", type="garage", endpoint="http://x", bucket="b", region="garage",
        ),
    )
    resp = client.post(
        "/api/database-dumps/import",
        data={"db_name": "redis"},
        files={"file": ("dump.rdb", b"abc123", "application/octet-stream")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["is_imported"] is True
    assert body["size_bytes"] == 6


def test_create_dump_no_cluster_400(db, monkeypatch):
    # Deliberately does not use the `client` fixture — that one seeds a connected
    # cluster, which is exactly what this test needs absent.
    monkeypatch.setenv("WEAVERAI_DISABLE_AUTHZ", "1")
    c = TestClient(app)
    resp = c.post("/api/database-dumps", json={"db_name": "redis"})
    assert resp.status_code == 400


# --------------------------------------------------------------------------
# Dump target configuration (diagnose + override + reveal)
# --------------------------------------------------------------------------

def _fake_v1(pods=()):
    """CoreV1Api stand-in; the `client` fixture's cluster row is not reachable."""
    class _V1:
        def list_namespaced_pod(self, namespace=None, label_selector=None):
            items = list(pods)
            if label_selector:
                reqs = dict(p.split("=", 1) for p in label_selector.split(","))
                items = [p for p in items
                         if all((p.metadata.labels or {}).get(k) == v
                                for k, v in reqs.items())]
            return SimpleNamespace(items=items)

        def read_namespaced_pod(self, name=None, namespace=None):
            for p in pods:
                if p.metadata.name == name:
                    return p
            raise Exception("no pod")

        def read_namespaced_secret(self, name=None, namespace=None):
            raise Exception("no secret")

        def list_namespaced_service(self, namespace=None):
            return SimpleNamespace(items=[])

        def read_namespaced_endpoints(self, name=None, namespace=None):
            raise Exception("no endpoints")

    return _V1()


def _pod(name, instance):
    return SimpleNamespace(
        metadata=SimpleNamespace(name=name,
                                 labels={"app.kubernetes.io/instance": instance}),
        status=SimpleNamespace(phase="Running", pod_ip="10.0.0.1",
                               container_statuses=[SimpleNamespace(ready=True)]),
        spec=SimpleNamespace(node_name="n1",
                             containers=[SimpleNamespace(name="redis", env=[])]),
    )


def test_diagnose_unknown_target_404(client):
    assert client.get(
        "/api/database-dumps/config/no-such-app").status_code == 404


def test_diagnose_returns_static_half_when_probe_fails(client, monkeypatch):
    """A cluster row exists but is unreachable — still a 200 with the resolution."""
    monkeypatch.setattr(db_dump_service, "core_v1",
                        lambda *a, **kw: (_ for _ in ()).throw(Exception("unreachable")))
    resp = client.get("/api/database-dumps/config/redis")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["probed"] is False
    assert body["probe_error"]
    assert body["release_name"]["value"] == "redis"
    assert body["label_selector"]["value"] == "app.kubernetes.io/instance=redis"


def test_diagnose_reports_no_pod_with_near_miss(client, monkeypatch):
    monkeypatch.setattr(db_dump_service, "core_v1",
                        lambda *a, **kw: _fake_v1([_pod("redis-x-0", "redis-custom")]))
    resp = client.get("/api/database-dumps/config/redis")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["verdict"] == "no_pod"
    assert body["match_count"] == 0
    assert "No pod found" in body["message"]
    names = [e["name"] for e in body["near_miss"]["instance_labels"]]
    assert "redis-custom" in names


def test_diagnose_resolves_and_redacts(client, monkeypatch):
    monkeypatch.setattr(db_dump_service, "core_v1",
                        lambda *a, **kw: _fake_v1([_pod("redis-0", "redis")]))
    resp = client.get("/api/database-dumps/config/redis")
    body = resp.json()
    assert body["verdict"] == "resolved"
    assert body["pod"] == "redis-0"
    assert body["secrets_redacted"] is True
    assert "password" not in body
    assert body["dump_command"]


def test_put_override_returns_fresh_diagnosis(client, monkeypatch):
    monkeypatch.setattr(db_dump_service, "core_v1",
                        lambda *a, **kw: _fake_v1([_pod("redis-x-0", "redis-custom")]))
    # before: the default selector matches nothing
    assert client.get("/api/database-dumps/config/redis").json()["verdict"] == "no_pod"

    resp = client.put("/api/database-dumps/config/redis",
                      json={"release_name": "redis-custom"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["verdict"] == "resolved"
    assert body["pod"] == "redis-x-0"
    assert body["has_override"] is True
    assert body["release_name"]["source"] == "override"
    assert body["release_name"]["default_value"] == "redis"
    assert "release_name" in body["overridden_fields"]


def test_put_override_validation_reports_field_errors(client):
    resp = client.put("/api/database-dumps/config/redis",
                      json={"label_selector": "not valid!", "pg_port": "0"})
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert set(detail["field_errors"]) == {"label_selector", "pg_port"}


def test_put_override_rejects_engine_for_non_openwebui(client):
    resp = client.put("/api/database-dumps/config/redis",
                      json={"engine": "postgres"})
    assert resp.status_code == 400
    assert "engine" in resp.json()["detail"]["field_errors"]


def test_put_override_rejects_relative_sqlite_path(client):
    resp = client.put("/api/database-dumps/config/redis",
                      json={"sqlite_db_path": "relative.db"})
    assert resp.status_code == 400
    assert "sqlite_db_path" in resp.json()["detail"]["field_errors"]


def test_delete_override_clears_and_rediagnoses(client, monkeypatch):
    monkeypatch.setattr(db_dump_service, "core_v1",
                        lambda *a, **kw: _fake_v1([_pod("redis-0", "redis")]))
    client.put("/api/database-dumps/config/redis",
               json={"release_name": "redis-custom"})
    resp = client.delete("/api/database-dumps/config/redis")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["has_override"] is False
    assert body["overridden_fields"] == []
    assert body["release_name"]["source"] != "override"


def test_reveal_returns_unscrubbed_command(client, monkeypatch):
    monkeypatch.setattr(db_dump_service, "core_v1",
                        lambda *a, **kw: _fake_v1([_pod("redis-0", "redis")]))
    resp = client.post("/api/database-dumps/config/redis/reveal")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["db_name"] == "redis"
    assert db_dump_service.REDACTED not in (body["dump_command"] or "")


def test_dumpable_exposes_resolved_locator(client):
    body = client.get("/api/database-dumps/dumpable").json()
    row = next(d for d in body if d["db_name"] == "redis")
    assert row["release_name"] == "redis"
    assert row["label_selector"] == "app.kubernetes.io/instance=redis"
    assert row["has_override"] is False
