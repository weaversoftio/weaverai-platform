"""GET /api/components optional ?category= filter: discovery is scoped, not post-filtered."""

import pytest

from app.api import components as components_api
from app.services import component_service


@pytest.fixture
def two_category_catalog(catalog_root):
    for category, names in {"custom": ["alpha", "beta"], "database": ["pg"]}.items():
        for name in names:
            d = catalog_root / category / name
            d.mkdir(parents=True)
            (d / "pipeline.yaml").write_text(f"app_name: {name}\nhas_ui: false\ninstall: []\nuninstall: []\n")
    return catalog_root


@pytest.fixture
def status_calls(monkeypatch):
    calls = []

    def _fake_status(db, name, component_type):
        calls.append(name)
        return "available"

    monkeypatch.setattr(component_service, "get_component_status", _fake_status)
    return calls


def _names(result):
    return sorted(c.name for c in result)


def test_category_returns_only_that_category(two_category_catalog, status_calls, db_session):
    result = components_api.get_components(category="custom", db=db_session)
    assert _names(result) == ["alpha", "beta"]


def test_no_category_returns_all(two_category_catalog, status_calls, db_session):
    result = components_api.get_components(db=db_session)
    assert _names(result) == ["alpha", "beta", "pg"]


@pytest.mark.parametrize("category", ["components", "all", "common-bs", "generic", "databases-catalog", "nope", "", "   "])
def test_alias_unknown_or_empty_category_returns_empty(two_category_catalog, status_calls, db_session, category):
    assert components_api.get_components(category=category, db=db_session) == []
    assert status_calls == []


def test_category_is_normalised(two_category_catalog, status_calls, db_session):
    result = components_api.get_components(category=" Database ", db=db_session)
    assert _names(result) == ["pg"]


def test_enrichment_not_run_for_other_categories(two_category_catalog, status_calls, db_session):
    components_api.get_components(category="database", db=db_session)
    assert status_calls == ["pg"]
