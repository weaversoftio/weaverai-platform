import pytest
import yaml
from app.services import app_catalog


@pytest.fixture(autouse=True)
def _generic_app_chart(generic_app_chart):
    pass


def test_write_catalog_entry_defaults(catalog_root):
    entry_dir = app_catalog.write_catalog_entry("todo-app")
    assert entry_dir == catalog_root / "custom" / "todo-app"
    assert (entry_dir / "pipeline.yaml").exists()
    assert (entry_dir / "values.yaml").exists()
    assert (entry_dir / "httproute.yaml").exists()
    assert (entry_dir / "category.yaml").exists()
    assert (catalog_root / "custom" / "category.yaml").exists()
    meta = yaml.safe_load((catalog_root / "custom" / "category.yaml").read_text())
    assert meta["title"] == "Custom Apps"
    assert meta["description"] == "Apps scaffolded and deployed by app-pilot-mcp."


def test_write_catalog_entry_non_default_category_title(catalog_root):
    """Non-default categories must not reuse the 'Custom Apps' sidebar title."""
    app_catalog.write_catalog_entry("todo-app", category="team-tools")
    meta = yaml.safe_load((catalog_root / "team-tools" / "category.yaml").read_text())
    assert meta["title"] == "Team Tools"
    assert meta["title"] != "Custom Apps"


def test_write_catalog_entry_pipeline_is_runner_compatible(catalog_root):
    """apply_chart needs release_name/chart/values_file (task_executor's real shape).
    Deploys go through the *generic* install path (not mcp_catalog.py's bespoke
    dispatch), and task_executor._resolve_chart_path only auto-populates $CHART_PATH
    from a chart-<version>.tgz physically present in the entry's own directory — so
    a copy of the shared generic-app chart must be shipped there, matching every
    other regular catalog component's convention."""
    app_catalog.write_catalog_entry(
        "todo-app", port=8000, image_repository="weaverai-registry.local/apps/todo-app",
        hostname="todo-app.example.com",
    )
    entry_dir = catalog_root / "custom" / "todo-app"
    p = yaml.safe_load((entry_dir / "pipeline.yaml").read_text())

    assert p["app_name"] == "todo-app"
    assert p["has_ui"] is True
    assert p["vars"]["RELEASE_NAME"]["default"] == "todo-app"
    assert p["vars"]["NAMESPACE"]["default"] == "apps"
    assert p["vars"]["HTTPROUTE_HOSTNAME"]["default"] == "todo-app.example.com"
    assert p["vars"]["IMAGE_REPOSITORY"]["default"] == "weaverai-registry.local/apps/todo-app"
    assert p["vars"]["IMAGE_TAG"]["default"] == "latest"

    install_step = next(t for t in p["install"] if t["task"] == "apply_chart")
    assert install_step["release_name"] == "$RELEASE_NAME"
    assert install_step["chart"] == "$CHART_PATH"
    assert install_step["values_file"] == "$VALUES_FILE"

    httproute_steps = [t for t in p["install"] if t["task"] == "apply_yaml"]
    assert httproute_steps == [{"task": "apply_yaml", "file": "httproute.yaml", "namespace": "$NAMESPACE"}]

    uninstall_delete = next(t for t in p["uninstall"] if t["task"] == "delete_release")
    assert uninstall_delete["release_name"] == "$RELEASE_NAME"

    chart_files = list(entry_dir.glob("chart-*.tgz"))
    assert [f.name for f in chart_files] == ["chart-0.1.0.tgz"]

    values = yaml.safe_load((entry_dir / "values.yaml").read_text())
    assert values["image"] == {"repository": "$IMAGE_REPOSITORY", "tag": "$IMAGE_TAG"}
    assert values["port"] == 8000

    httproute = yaml.safe_load((entry_dir / "httproute.yaml").read_text())
    assert httproute["spec"]["hostnames"] == ["$HTTPROUTE_HOSTNAME"]
    assert httproute["spec"]["rules"][0]["backendRefs"][0]["port"] == 8000
    # Regression test: an unspecified parentRef namespace defaults to the HTTPRoute's
    # OWN namespace (apps), not the Gateway's (platform) — silently producing a
    # route nginx-gateway-fabric never attaches, with no error surfaced anywhere.
    parent_ref = httproute["spec"]["parentRefs"][0]
    assert parent_ref["name"] == "weaverai-gateway-fabric"
    assert parent_ref["namespace"] == "platform"


def test_write_catalog_entry_uses_default_registry_host_when_none_configured(catalog_root):
    entry_dir = app_catalog.write_catalog_entry("todo-app")
    p = yaml.safe_load((entry_dir / "pipeline.yaml").read_text())
    assert p["vars"]["IMAGE_REPOSITORY"]["default"] == "weaverai-registry.local/apps/todo-app"


def test_write_catalog_entry_uses_cluster_registry_host_when_configured(catalog_root):
    """Regression test: the registry host used to be hardcoded to
    'weaverai-registry.local' regardless of an admin-renamed registry
    (Cluster.default_image_registry), silently breaking image push/pull."""
    entry_dir = app_catalog.write_catalog_entry("todo-app", registry_host="my-registry.example.com")
    p = yaml.safe_load((entry_dir / "pipeline.yaml").read_text())
    assert p["vars"]["IMAGE_REPOSITORY"]["default"] == "my-registry.example.com/apps/todo-app"


def test_write_catalog_entry_rejects_bad_name(catalog_root):
    with pytest.raises(ValueError):
        app_catalog.write_catalog_entry("Bad_Name")


def test_write_catalog_entry_rejects_path_traversal_category(catalog_root):
    with pytest.raises(ValueError):
        app_catalog.write_catalog_entry("todo-app", category="../../../../tmp/evil")


def test_delete_catalog_entry_rejects_path_traversal_category(catalog_root):
    with pytest.raises(ValueError):
        app_catalog.delete_catalog_entry("todo-app", category="../../../../tmp/evil")


def test_write_catalog_entry_is_idempotent(catalog_root):
    app_catalog.write_catalog_entry("todo-app", port=8000)
    app_catalog.write_catalog_entry("todo-app", port=9000)
    entry_dir = catalog_root / "custom" / "todo-app"
    values = yaml.safe_load((entry_dir / "values.yaml").read_text())
    assert values["port"] == 9000


def test_read_pipeline_roundtrip(catalog_root):
    app_catalog.write_catalog_entry("todo-app")
    pipeline = app_catalog.read_pipeline("todo-app")
    assert pipeline["app_name"] == "todo-app"


def test_read_pipeline_missing_raises(catalog_root):
    with pytest.raises(FileNotFoundError):
        app_catalog.read_pipeline("does-not-exist")


def test_delete_catalog_entry(catalog_root):
    app_catalog.write_catalog_entry("todo-app")
    entry_dir = catalog_root / "custom" / "todo-app"
    assert entry_dir.exists()
    app_catalog.delete_catalog_entry("todo-app")
    assert not entry_dir.exists()


def test_delete_catalog_entry_missing_is_noop(catalog_root):
    app_catalog.delete_catalog_entry("does-not-exist")
