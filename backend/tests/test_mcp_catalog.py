import pytest
import yaml
from app.services import mcp_catalog


def test_validate_name_kebab():
    mcp_catalog.validate_name("good-name")
    with pytest.raises(ValueError):
        mcp_catalog.validate_name("Bad_Name")
    with pytest.raises(ValueError):
        mcp_catalog.validate_name("")


def test_validate_semver():
    mcp_catalog.validate_semver("1.0.0")
    mcp_catalog.validate_semver("0.1.2")
    with pytest.raises(ValueError):
        mcp_catalog.validate_semver("v1")
    with pytest.raises(ValueError):
        mcp_catalog.validate_semver("1.2")


def test_highest_semver():
    assert mcp_catalog.highest_semver(["0.1.0", "0.1.10", "0.2.0"]) == "0.2.0"
    assert mcp_catalog.highest_semver(["1.0.0", "0.9.9"]) == "1.0.0"


def test_validate_manifest_image_only():
    m = mcp_catalog.validate_manifest({
        "kind": "http", "transport": "http", "image": "x/y:1",
        "tags": ["a"], "public": True,
    })
    assert m["kind"] == "http"


def test_validate_manifest_external():
    m = mcp_catalog.validate_manifest({
        "kind": "external", "transport": "sse",
        "upstream_url": "https://example.com/mcp",
    })
    assert m["upstream_url"].startswith("https://")


def test_validate_manifest_rejects_missing_image():
    with pytest.raises(ValueError):
        mcp_catalog.validate_manifest({"kind": "http", "transport": "http"})


def test_validate_manifest_cluster_access_defaults_false():
    m = mcp_catalog.validate_manifest({"kind": "http", "transport": "http", "image": "x/y:1"})
    assert m["cluster_access"] is False


def test_validate_manifest_cluster_access_opt_in():
    m = mcp_catalog.validate_manifest({
        "kind": "http", "transport": "http", "image": "x/y:1", "cluster_access": True,
    })
    assert m["cluster_access"] is True


def test_validate_manifest_env_defaults_empty():
    m = mcp_catalog.validate_manifest({"kind": "http", "transport": "http", "image": "x/y:1"})
    assert m["env"] == []


def test_validate_manifest_env_passthrough():
    env = [{"name": "TOKEN", "valueFrom": {"secretKeyRef": {"name": "s", "key": "TOKEN"}}}]
    m = mcp_catalog.validate_manifest({
        "kind": "http", "transport": "http", "image": "x/y:1", "env": env,
    })
    assert m["env"] == env


def test_write_catalog_entry(catalog_root):
    mcp_catalog.write_catalog_entry(
        name="echo",
        version="0.1.0",
        manifest={"kind": "http", "transport": "http", "image": "ghcr.io/x/echo:0.1.0",
                  "tools_introspect": True, "tags": ["demo"]},
    )
    entry_dir = catalog_root / "mcp" / "echo"
    assert (entry_dir / "pipeline.yaml").exists()
    p = yaml.safe_load((entry_dir / "pipeline.yaml").read_text())
    assert p["mcp"]["kind"] == "http"
    assert p["mcp"]["image"].endswith(":0.1.0")
    assert p["app_name"] == "echo"
    assert (entry_dir / "category.yaml").exists()
    assert (entry_dir / "values.yaml").exists()


def test_write_catalog_entry_pipeline_is_runner_compatible(catalog_root):
    """Regression test for the pipeline_executor/task_executor shape mismatch bug:
    apply_chart needs release_name/values_file (not release/inline-values), and
    NAMESPACE must be declared in vars: so the generic install-check reads it."""
    mcp_catalog.write_catalog_entry(
        name="echo", version="0.1.0",
        manifest={"kind": "http", "transport": "http", "image": "ghcr.io/x/echo:0.1.0"},
    )
    entry_dir = catalog_root / "mcp" / "echo"
    p = yaml.safe_load((entry_dir / "pipeline.yaml").read_text())

    assert p["vars"]["NAMESPACE"]["default"] == "mcps"
    assert p["vars"]["RELEASE_NAME"]["default"] == "echo"

    install_step = next(t for t in p["install"] if t["task"] == "apply_chart")
    assert install_step["release_name"] == "$RELEASE_NAME"
    assert install_step["chart"] == "$CHART_PATH"
    assert install_step["values_file"] == "$VALUES_FILE"
    assert "values" not in install_step  # old inline-values shape task_executor never read

    uninstall_step = next(t for t in p["uninstall"] if t["task"] == "delete_release")
    assert uninstall_step["release_name"] == "$RELEASE_NAME"

    values = yaml.safe_load((entry_dir / "values.yaml").read_text())
    assert values["image"] == "ghcr.io/x/echo:0.1.0"
    assert values["transport"] == "http"
    assert values["port"] == 8080
    assert values["clusterAccess"] == {"enabled": False, "level": "readonly"}
    assert p["vars"]["REGISTRY_NODE_IP"]["default"] == ""


def test_write_catalog_entry_wires_registry_host_alias(catalog_root):
    """Regression test: dev-mcp's registry_repos_list/etc. tools call
    https://weaverai-registry.local/..., but that hostname only resolves via a
    node-level /etc/hosts entry (install-zot.sh) that plain pod DNS never sees —
    the pod needs its own hostAliases entry, same fix act-runner.yaml already has."""
    mcp_catalog.write_catalog_entry(
        name="dev-mcp", version="0.1.0",
        manifest={"kind": "http", "transport": "http", "image": "x/dev-mcp:0.1.0"},
    )
    values = yaml.safe_load((catalog_root / "mcp" / "dev-mcp" / "values.yaml").read_text())
    assert values["hostAliases"] == [
        {"ip": "$REGISTRY_NODE_IP", "hostnames": ["weaverai-registry.local"]}
    ]


def test_write_catalog_entry_cluster_access_flows_to_values(catalog_root):
    """Entries that declare cluster_access (e.g. kubernetes-mcp-server) need the chart
    to grant their pod a ServiceAccount with real RBAC, or every k8s API call the
    server makes is rejected with 'forbidden' under the mcps namespace default SA."""
    mcp_catalog.write_catalog_entry(
        name="kubernetes-mcp-server", version="0.0.63",
        manifest={"kind": "http", "transport": "http", "image": "ghcr.io/x/kmcp:0.0.63",
                  "cluster_access": True},
    )
    values = yaml.safe_load((catalog_root / "mcp" / "kubernetes-mcp-server" / "values.yaml").read_text())
    # "admin" level is not reachable via the publish API — see mcp_catalog.py; the
    # chart's own values.yaml documents how an operator can opt into it by hand.
    assert values["clusterAccess"] == {"enabled": True, "level": "readonly"}


def test_write_catalog_entry_env_flows_to_values(catalog_root):
    env = [{"name": "GITEA_PAT", "valueFrom": {"secretKeyRef": {"name": "dev-mcp-secrets", "key": "GITEA_PAT"}}}]
    mcp_catalog.write_catalog_entry(
        name="dev-mcp", version="0.1.0",
        manifest={"kind": "http", "transport": "http", "image": "x/dev-mcp:0.1.0", "env": env},
    )
    values = yaml.safe_load((catalog_root / "mcp" / "dev-mcp" / "values.yaml").read_text())
    assert values["env"] == env


def test_write_catalog_entry_external_has_no_install_steps(catalog_root):
    mcp_catalog.write_catalog_entry(
        name="ctx7", version="0.1.0",
        manifest={"kind": "external", "transport": "sse", "upstream_url": "https://example.com/mcp"},
    )
    p = yaml.safe_load((catalog_root / "mcp" / "ctx7" / "pipeline.yaml").read_text())
    assert p["install"] == []
    assert p["uninstall"] == []


def test_dispatch_install_uses_real_pipeline_runner(catalog_root, db_session, monkeypatch):
    """Regression test for the dead pipeline_executor bug: dispatch_install must go
    through pipeline_execution_service (component_type='mcp'), not the legacy runner."""
    from app import models
    from app.services import pipeline_execution_service

    db_session.add(models.Cluster(name="c1", api_url="https://k8s.local", token="t", is_connected=True))
    db_session.commit()

    captured = {}
    def _fake_execute(**kwargs):
        captured.update(kwargs)
        return True, "ok", None
    monkeypatch.setattr(pipeline_execution_service, "execute_pipeline_yaml", _fake_execute)
    monkeypatch.setattr(mcp_catalog, "get_mcp_chart_path", lambda: __import__("pathlib").Path("/fake/mcp-server-0.1.0.tgz"))

    service_url, status = mcp_catalog.dispatch_install(
        db_session, "echo", "0.1.0", {"kind": "http", "transport": "http", "image": "x"},
    )

    assert status == "ready"
    assert service_url == "http://echo.mcps.svc:8080"
    assert captured["component_type"] == "mcp"
    assert captured["pipeline_type"] == "install"
    assert captured["variables"]["RELEASE_NAME"] == "echo"
    assert captured["variables"]["NAMESPACE"] == "mcps"
    assert captured["variables"]["CHART_PATH"] == "/fake/mcp-server-0.1.0.tgz"


def test_dispatch_install_raises_on_pipeline_failure(catalog_root, db_session, monkeypatch):
    from app import models
    from app.services import pipeline_execution_service

    db_session.add(models.Cluster(name="c1", api_url="https://k8s.local", token="t", is_connected=True))
    db_session.commit()
    monkeypatch.setattr(pipeline_execution_service, "execute_pipeline_yaml",
                        lambda **kw: (False, "helm error", None))
    monkeypatch.setattr(mcp_catalog, "get_mcp_chart_path", lambda: __import__("pathlib").Path("/fake.tgz"))

    with pytest.raises(RuntimeError):
        mcp_catalog.dispatch_install(db_session, "echo", "0.1.0",
                                     {"kind": "http", "transport": "http", "image": "x"})


def test_dispatch_install_external_is_noop(db_session):
    service_url, status = mcp_catalog.dispatch_install(
        db_session, "ctx7", "0.1.0", {"kind": "external", "transport": "sse", "upstream_url": "https://x"},
    )
    assert service_url is None
    assert status == "ready"


def test_dispatch_uninstall_uses_real_pipeline_runner(catalog_root, db_session, monkeypatch):
    from app import models
    from app.services import pipeline_execution_service

    db_session.add(models.Cluster(name="c1", api_url="https://k8s.local", token="t", is_connected=True))
    db_session.commit()

    captured = {}
    def _fake_execute(**kwargs):
        captured.update(kwargs)
        return True, "ok", None
    monkeypatch.setattr(pipeline_execution_service, "execute_pipeline_yaml", _fake_execute)

    mcp_catalog.dispatch_uninstall(db_session, "echo", {"kind": "http", "transport": "http", "image": "x"})

    assert captured["pipeline_type"] == "uninstall"
    assert captured["component_type"] == "mcp"
    assert captured["variables"]["RELEASE_NAME"] == "echo"


def test_dispatch_uninstall_external_is_noop(db_session, monkeypatch):
    from app.services import pipeline_execution_service
    called = []
    monkeypatch.setattr(pipeline_execution_service, "execute_pipeline_yaml",
                        lambda **kw: called.append(1))
    mcp_catalog.dispatch_uninstall(db_session, "ctx7", {"kind": "external"})
    assert called == []
