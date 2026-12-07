import pytest
from app.catalog_paths import (
    get_generic_app_chart_path,
    get_mcp_catalog_root,
    get_mcp_chart_path,
    get_skills_seed_root,
)


def test_mcp_catalog_root_from_env(tmp_path, monkeypatch):
    root = tmp_path / "apps"
    (root / "mcp").mkdir(parents=True)
    monkeypatch.setenv("WEAVERAI_CATALOG_ROOT", str(root))
    p = get_mcp_catalog_root()
    assert p == (root / "mcp").resolve()
    assert p.is_dir()


def test_mcp_chart_path_missing_raises(tmp_path, monkeypatch):
    root = tmp_path / "apps"
    root.mkdir(parents=True)
    monkeypatch.setenv("WEAVERAI_CATALOG_ROOT", str(root))
    with pytest.raises(FileNotFoundError):
        get_mcp_chart_path()


def test_mcp_chart_path_picks_newest(tmp_path, monkeypatch):
    root = tmp_path / "apps"
    chart_dir = root / "_shared" / "mcp-server-chart"
    chart_dir.mkdir(parents=True)
    (chart_dir / "mcp-server-0.1.0.tgz").write_bytes(b"old")
    (chart_dir / "mcp-server-0.2.0.tgz").write_bytes(b"new")
    monkeypatch.setenv("WEAVERAI_CATALOG_ROOT", str(root))
    p = get_mcp_chart_path()
    assert p.name == "mcp-server-0.2.0.tgz"


def test_generic_app_chart_path_missing_raises(tmp_path, monkeypatch):
    root = tmp_path / "apps"
    root.mkdir(parents=True)
    monkeypatch.setenv("WEAVERAI_CATALOG_ROOT", str(root))
    with pytest.raises(FileNotFoundError):
        get_generic_app_chart_path()


def test_skills_seed_root_default_is_ops_set(tmp_path, monkeypatch):
    root = tmp_path / "apps"
    (root / "_shared" / "skills").mkdir(parents=True)
    monkeypatch.setenv("WEAVERAI_CATALOG_ROOT", str(root))
    monkeypatch.delenv("CUSTOMER_EXPLORATION_FLAG", raising=False)
    p = get_skills_seed_root()
    assert p == (root / "_shared" / "skills").resolve()


def test_generic_app_chart_path_picks_newest(tmp_path, monkeypatch):
    root = tmp_path / "apps"
    chart_dir = root / "_shared" / "generic-app-chart"
    chart_dir.mkdir(parents=True)
    (chart_dir / "generic-app-chart-0.1.0.tgz").write_bytes(b"old")
    (chart_dir / "generic-app-chart-0.2.0.tgz").write_bytes(b"new")
    monkeypatch.setenv("WEAVERAI_CATALOG_ROOT", str(root))
    p = get_generic_app_chart_path()
    assert p.name == "generic-app-chart-0.2.0.tgz"
