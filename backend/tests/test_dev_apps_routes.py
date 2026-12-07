def test_scaffold_creates_entry(client, catalog_root, generic_app_chart):
    r = client.post("/api/dev-apps/scaffold", json={
        "name": "todo-app", "port": 8000,
        "image_repository": "weaverai-registry.local/apps/todo-app",
        "hostname": "todo-app.example.com",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "todo-app"
    assert body["category"] == "custom"
    assert body["httproute_hostname"] == "todo-app.example.com"
    assert body["image_repository"] == "weaverai-registry.local/apps/todo-app"
    assert (catalog_root / "custom" / "todo-app" / "pipeline.yaml").exists()


def test_scaffold_defaults_hostname_and_image(client, catalog_root, generic_app_chart):
    r = client.post("/api/dev-apps/scaffold", json={"name": "todo-app"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["httproute_hostname"] == "todo-app.example.com"
    assert body["image_repository"] == "weaverai-registry.local/apps/todo-app"


def test_scaffold_rejects_bad_name(client, catalog_root):
    r = client.post("/api/dev-apps/scaffold", json={"name": "Bad_Name"})
    assert r.status_code == 400


def test_scaffold_missing_generic_app_chart_returns_clean_error(client, catalog_root):
    """Regression test: scaffold() only caught ValueError; a missing generic-app
    chart (get_generic_app_chart_path raising FileNotFoundError, e.g. an older
    AppsBundle that hasn't delivered it yet) used to leak as an unhandled 500
    instead of a structured, actionable error."""
    r = client.post("/api/dev-apps/scaffold", json={"name": "todo-app"})
    assert r.status_code == 503
    assert "chart" in r.json()["detail"].lower()


def test_scaffold_uses_cluster_registry_host_when_configured(client, db_session, catalog_root, generic_app_chart):
    """Regression test: scaffold used to hardcode weaverai-registry.local
    regardless of an admin-renamed registry (Cluster.default_image_registry)."""
    from app import models

    db_session.add(models.Cluster(
        name="c1", api_url="https://k8s.local", token="t", is_connected=True,
        default_image_registry="my-registry.example.com",
    ))
    db_session.commit()

    r = client.post("/api/dev-apps/scaffold", json={"name": "todo-app"})
    assert r.status_code == 200, r.text
    assert r.json()["image_repository"] == "my-registry.example.com/apps/todo-app"
