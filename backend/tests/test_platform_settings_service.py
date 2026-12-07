"""Unit tests for the singleton-ish PlatformSettings row and its
`get_default_namespace` helper -- seed-from-config on first read, and
override-after-PUT via the same get_or_create path the admin API uses."""
from app import models
from app.services import platform_settings_service


def test_get_default_namespace_seeds_from_config(db, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "default_namespace", "seeded-ns")

    assert platform_settings_service.get_default_namespace(db) == "seeded-ns"
    row = db.query(models.PlatformSettings).first()
    assert row is not None
    assert row.default_namespace == "seeded-ns"


def test_get_or_create_settings_is_a_singleton(db):
    row1 = platform_settings_service.get_or_create_settings(db)
    row2 = platform_settings_service.get_or_create_settings(db)
    assert row1.id == row2.id
    assert db.query(models.PlatformSettings).count() == 1


def test_get_default_namespace_reflects_admin_update(db):
    # First read seeds the row from config (default "platform" in tests).
    assert platform_settings_service.get_default_namespace(db) == "platform"

    # Simulate the admin PUT /api/management/platform-settings flow.
    row = platform_settings_service.get_or_create_settings(db)
    row.default_namespace = "prod-namespace"
    db.commit()

    # A fresh read (no caching) picks up the override immediately.
    assert platform_settings_service.get_default_namespace(db) == "prod-namespace"
