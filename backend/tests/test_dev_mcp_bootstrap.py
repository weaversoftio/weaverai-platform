from app import models


def _configure_dev_mcp(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "enable_dev_mcp_auto_install", True)
    monkeypatch.setattr(settings, "dev_mcp_image", "registry.local/dev-mcp:0.1.0")
    monkeypatch.setattr(settings, "dev_mcp_gitea_admin_user", "gitea-admin")
    monkeypatch.setattr(settings, "dev_mcp_gitea_admin_password", "hunter2")


def _stub_publish_install(monkeypatch):
    import app.api.mcp as mcp_api

    monkeypatch.setattr(mcp_api, "_do_publish", lambda db, name, version, manifest: None)
    monkeypatch.setattr(mcp_api, "_start_install", lambda db, name: None)


def test_dev_mcp_bootstrap_creates_namespace_before_secret(db, monkeypatch):
    """Regression test: the Secret used to be applied to namespace 'mcps' before
    anything created that namespace (ensure_namespace only runs later, in a
    background thread kicked off by _start_install) — failing on a fresh cluster."""
    from app import main

    _configure_dev_mcp(monkeypatch)
    _stub_publish_install(monkeypatch)

    db.add(models.Cluster(name="c1", api_url="https://k8s.local", token="t", is_connected=True))
    db.commit()

    calls = []

    def fake_run_kubectl(args, api_url, token, stdin_data=None):
        calls.append(stdin_data)
        return True, "ok"

    monkeypatch.setattr("app.services.kubectl_runner.run_kubectl", fake_run_kubectl)

    main.run_dev_mcp_bootstrap_once()

    assert len(calls) == 2, calls
    assert "kind: Namespace" in calls[0]
    assert "kind: Secret" in calls[1]


def test_dev_mcp_bootstrap_does_not_leak_service_token_on_failure(db, monkeypatch):
    """Regression test: the admin ServiceToken used to be committed as its own
    standalone transaction (step 1), before later steps that can fail and cause
    the whole function to re-run (and re-mint a fresh token) on every restart —
    accumulating unrevoked admin-privileged tokens with each failed attempt."""
    from app import main

    _configure_dev_mcp(monkeypatch)

    db.add(models.Cluster(name="c1", api_url="https://k8s.local", token="t", is_connected=True))
    db.commit()

    # First kubectl call (ensure-namespace) fails -> whole bootstrap must abort
    # with nothing committed, not even the service token minted in step 1.
    monkeypatch.setattr(
        "app.services.kubectl_runner.run_kubectl",
        lambda args, api_url, token, stdin_data=None: (False, "boom"),
    )

    main.run_dev_mcp_bootstrap_once()

    tokens = db.query(models.ServiceToken).filter_by(name="dev-mcp-bootstrap").all()
    assert tokens == []


def test_dev_mcp_bootstrap_sets_completed_flag_on_success(db, monkeypatch):
    from app import main

    _configure_dev_mcp(monkeypatch)
    _stub_publish_install(monkeypatch)

    cluster = models.Cluster(name="c1", api_url="https://k8s.local", token="t", is_connected=True)
    db.add(cluster)
    db.commit()

    monkeypatch.setattr(
        "app.services.kubectl_runner.run_kubectl",
        lambda args, api_url, token, stdin_data=None: (True, "ok"),
    )

    main.run_dev_mcp_bootstrap_once()

    db.refresh(cluster)
    assert cluster.dev_mcp_bootstrap_completed is True
