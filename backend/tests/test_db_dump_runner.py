"""Tests for the dump/restore background runners.

These are the first tests over ``_run_dump``/``_run_restore``; they exist mainly
to pin the failure path, which is what users actually hit: the runner is where
"No pod found" is raised, and that message is the only diagnostic that reaches
the dump row.

The runners open their own ``SessionLocal()`` (the request session isn't
thread-safe). ``conftest`` sets ``DATABASE_URL`` before ``app`` is imported, so
that session shares the test engine and sees rows the ``db`` fixture committed.
"""
from types import SimpleNamespace

import pytest

from app import models
from app.services import backup_service
from app.services import db_dump_service as dd


def _pod(name, labels=None, phase="Running", containers=("app",)):
    return SimpleNamespace(
        metadata=SimpleNamespace(name=name, labels=labels or {}),
        status=SimpleNamespace(phase=phase, pod_ip="10.0.0.5",
                               container_statuses=[SimpleNamespace(ready=True)]),
        spec=SimpleNamespace(
            node_name="n1",
            containers=[SimpleNamespace(name=c, env=[]) for c in containers]),
    )


class _FakeV1:
    def __init__(self, pods=None):
        self._pods = pods or []
        self.deleted = []

    def list_namespaced_pod(self, namespace=None, label_selector=None):
        items = self._pods
        if label_selector:
            reqs = dict(p.split("=", 1) for p in label_selector.split(","))
            items = [p for p in items
                     if all((p.metadata.labels or {}).get(k) == v
                            for k, v in reqs.items())]
        return SimpleNamespace(items=items)

    def read_namespaced_pod(self, name=None, namespace=None):
        for p in self._pods:
            if p.metadata.name == name:
                return p
        raise Exception(f"no pod {name}")

    def read_namespaced_secret(self, name=None, namespace=None):
        raise Exception("no secret")

    def list_namespaced_service(self, namespace=None):
        return SimpleNamespace(items=[])

    def read_namespaced_endpoints(self, name=None, namespace=None):
        raise Exception("no endpoints")

    def delete_namespaced_pod(self, name=None, namespace=None):
        self.deleted.append((namespace, name))


@pytest.fixture
def runner_env(db, monkeypatch):
    """Stub storage + exec so only resolution and orchestration are exercised."""
    target = models.BackupStorageTarget(
        name="t", type="garage", endpoint="http://s3", bucket="b",
        access_key="a", secret_key="s",
    )
    db.add(target)
    db.commit()
    db.refresh(target)

    calls = {"capture": [], "feed": [], "uploaded": []}

    monkeypatch.setattr(backup_service, "get_target", lambda db_, tid: target)
    monkeypatch.setattr(backup_service, "hydrate_target_credentials",
                        lambda db_, t, *a, **kw: t)

    def fake_capture(v1, pod, namespace, container, cmd):
        calls["capture"].append(
            {"pod": pod, "namespace": namespace, "container": container, "cmd": cmd})
        return b"DUMPBYTES"

    def fake_feed(v1, pod, namespace, container, cmd, data):
        calls["feed"].append(
            {"pod": pod, "namespace": namespace, "container": container,
             "cmd": cmd, "data": data})
        return "restored"

    monkeypatch.setattr(dd, "_exec_capture", fake_capture)
    monkeypatch.setattr(dd, "_exec_feed", fake_feed)
    monkeypatch.setattr(dd, "upload_dump",
                        lambda t, key, data: calls["uploaded"].append(key) or len(data))
    monkeypatch.setattr(dd, "fetch_dump", lambda t, key: b"DUMPBYTES")
    return SimpleNamespace(target=target, calls=calls)


def _component(db, name="open-webui", namespace="platform", release=None):
    db.add(models.InfrastructureComponent(
        name=name, version="1", status="installed", namespace=namespace,
        installation_state="completed",
        install_variables_json={"RELEASE_NAME": release} if release else None))
    db.commit()


def _dump_row(db, target, db_name="open-webui", method="db", engine="sqlite",
              namespace="platform", object_key=None, status="running"):
    row = models.DatabaseDump(
        db_name=db_name, method=method, engine=engine, namespace=namespace,
        target_id=target.id, ext="sqlite.gz", status=status,
        object_key=object_key,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


# --- the failure path -------------------------------------------------------

def test_run_dump_no_pod_error_names_release_selector_and_hints(
        db, monkeypatch, runner_env):
    """The reported bug, end to end: the dump fails, and the row's error now
    contains everything needed to fix it."""
    _component(db, "open-webui")            # claimed: no RELEASE_NAME
    v1 = _FakeV1([_pod("owui-prod-0", {"app.kubernetes.io/instance": "owui-prod"})])
    monkeypatch.setattr(dd, "core_v1", lambda *a, **kw: v1)
    row = _dump_row(db, runner_env.target)

    dd._run_dump(row.id, "https://k8s", "tok")

    db.expire_all()
    row = db.query(models.DatabaseDump).get(row.id)
    assert row.status == "failed"
    assert "No pod found" in row.error
    assert "app.kubernetes.io/instance=open-webui" in row.error
    assert "platform" in row.error
    assert "owui-prod" in row.error            # the near-miss hint
    assert "/api/database-dumps/config/open-webui" in row.error
    assert runner_env.calls["capture"] == []   # nothing was executed


def test_create_dump_row_trusts_live_pod_over_stale_component_row(
        db, monkeypatch, runner_env):
    """The reported bug: a component row a later pipeline step marked
    uninstalled/failed after the app itself deployed fine (open-webui, n8n,
    gitea per the 1.3.2 release notes) must not block a dump of an app that
    is demonstrably running — create_dump_row is what POST /api/database-dumps
    calls, and it used to hard-fail on the stale row alone even though the
    live probe below it found the pod just fine."""
    db.add(models.InfrastructureComponent(
        name="open-webui", version="1", status="uninstalled",
        namespace="platform", installation_state="failed"))
    db.commit()
    v1 = _FakeV1([_pod("open-webui-0", {"app.kubernetes.io/instance": "open-webui"})])
    monkeypatch.setattr(dd, "core_v1", lambda *a, **kw: v1)

    row = dd.create_dump_row(db, "open-webui", api_url="https://k8s", token="tok")

    assert row.status == "running"


def test_run_dump_no_driver_message(db, monkeypatch, runner_env):
    monkeypatch.setattr(dd, "core_v1", lambda *a, **kw: _FakeV1())
    row = _dump_row(db, runner_env.target, db_name="mystery-db")
    dd._run_dump(row.id, "https://k8s", "tok")
    db.expire_all()
    row = db.query(models.DatabaseDump).get(row.id)
    assert row.status == "failed"
    assert "dump driver" in row.error


# --- the fix ----------------------------------------------------------------

def test_run_dump_with_override_selector_succeeds(db, monkeypatch, runner_env):
    _component(db, "open-webui")
    db.add(models.DumpConfigOverride(
        db_name="open-webui", method="db", release_name="owui-prod"))
    db.commit()
    v1 = _FakeV1([_pod("owui-prod-0", {"app.kubernetes.io/instance": "owui-prod"},
                       containers=("open-webui",))])
    monkeypatch.setattr(dd, "core_v1", lambda *a, **kw: v1)
    row = _dump_row(db, runner_env.target)

    dd._run_dump(row.id, "https://k8s", "tok")

    db.expire_all()
    row = db.query(models.DatabaseDump).get(row.id)
    assert row.status == "completed", row.error
    assert row.object_key
    assert row.size_bytes == len(b"DUMPBYTES")
    call = runner_env.calls["capture"][0]
    assert call["pod"] == "owui-prod-0"
    assert call["namespace"] == "platform"
    assert "/app/backend/data/webui.db" in call["cmd"]


def test_run_dump_uses_overridden_sqlite_path(db, monkeypatch, runner_env):
    _component(db, "open-webui")
    db.add(models.DumpConfigOverride(
        db_name="open-webui", method="db", release_name="owui",
        sqlite_db_path="/data/elsewhere.db"))
    db.commit()
    v1 = _FakeV1([_pod("owui-0", {"app.kubernetes.io/instance": "owui"})])
    monkeypatch.setattr(dd, "core_v1", lambda *a, **kw: v1)
    row = _dump_row(db, runner_env.target)

    dd._run_dump(row.id, "https://k8s", "tok")

    db.expire_all()
    assert db.query(models.DatabaseDump).get(row.id).status == "completed"
    assert "/data/elsewhere.db" in runner_env.calls["capture"][0]["cmd"]


def test_run_dump_honours_namespace_override(db, monkeypatch, runner_env):
    _component(db, "redis", namespace="platform")
    db.add(models.DumpConfigOverride(
        db_name="redis", method="db", namespace="data"))
    db.commit()
    v1 = _FakeV1([_pod("redis-0", {"app.kubernetes.io/instance": "redis"})])
    monkeypatch.setattr(dd, "core_v1", lambda *a, **kw: v1)
    row = _dump_row(db, runner_env.target, db_name="redis", engine="redis")

    dd._run_dump(row.id, "https://k8s", "tok")

    db.expire_all()
    row = db.query(models.DatabaseDump).get(row.id)
    assert row.status == "completed", row.error
    assert row.namespace == "data"
    assert runner_env.calls["capture"][0]["namespace"] == "data"


# --- restore ----------------------------------------------------------------

def test_run_restore_no_pod_error_is_symmetrical(db, monkeypatch, runner_env):
    _component(db, "open-webui")
    v1 = _FakeV1([_pod("owui-prod-0", {"app.kubernetes.io/instance": "owui-prod"})])
    monkeypatch.setattr(dd, "core_v1", lambda *a, **kw: v1)
    row = models.DatabaseDumpRestore(
        dump_id=None, object_key="dumps/x", db_name="open-webui", method="db",
        engine="sqlite", namespace="platform", target_id=runner_env.target.id,
        status="running")
    db.add(row)
    db.commit()
    db.refresh(row)

    dd._run_restore(row.id, "https://k8s", "tok")

    db.expire_all()
    row = db.query(models.DatabaseDumpRestore).get(row.id)
    assert row.status == "failed"
    assert "No pod found" in row.logs
    assert "owui-prod" in row.logs


def test_run_restore_restarts_the_workload_via_resolved_selector(
        db, monkeypatch, runner_env):
    """sqlite restores need a pod roll; it must target the app selector."""
    _component(db, "open-webui")
    db.add(models.DumpConfigOverride(
        db_name="open-webui", method="db", release_name="owui-prod"))
    db.commit()
    v1 = _FakeV1([_pod("owui-prod-0", {"app.kubernetes.io/instance": "owui-prod"})])
    monkeypatch.setattr(dd, "core_v1", lambda *a, **kw: v1)
    row = models.DatabaseDumpRestore(
        dump_id=None, object_key="dumps/x", db_name="open-webui", method="db",
        engine="sqlite", namespace="platform", target_id=runner_env.target.id,
        status="running")
    db.add(row)
    db.commit()
    db.refresh(row)

    dd._run_restore(row.id, "https://k8s", "tok")

    db.expire_all()
    row = db.query(models.DatabaseDumpRestore).get(row.id)
    assert row.status == "completed", row.logs
    assert runner_env.calls["feed"][0]["pod"] == "owui-prod-0"
    assert v1.deleted == [("platform", "owui-prod-0")]
