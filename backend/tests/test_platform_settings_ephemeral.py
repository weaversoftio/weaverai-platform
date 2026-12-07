"""PlatformSettings ephemeral S3 fields + secret write-only behavior."""
from app import models
from app.services import platform_settings_service as ps


def test_gallery_ephemeral_not_configured_by_default(db):
    assert ps.gallery_ephemeral_configured(db) is False


def test_gallery_ephemeral_configured_when_required_fields_set(db):
    row = ps.get_or_create_settings(db)
    row.gallery_ephemeral_bucket = "platform-api-ephemeral"
    row.gallery_ephemeral_endpoint = "http://garage.platform.svc:3900"
    row.gallery_ephemeral_access_key = "AKIA"
    row.gallery_ephemeral_secret_key = "SECRET"
    db.commit()
    assert ps.gallery_ephemeral_configured(db) is True


def test_update_settings_secret_write_only(db):
    ps.update_settings(
        db,
        default_namespace="platform",
        gallery_ephemeral_bucket="platform-api-ephemeral",
        gallery_ephemeral_endpoint="http://garage.platform.svc:3900",
        gallery_ephemeral_access_key="AKIA",
        gallery_ephemeral_secret_key="SECRET1",
    )
    row = db.query(models.PlatformSettings).first()
    assert row.gallery_ephemeral_secret_key == "SECRET1"

    # Blank secret keeps existing.
    ps.update_settings(
        db,
        default_namespace="platform",
        gallery_ephemeral_bucket="platform-api-ephemeral",
        gallery_ephemeral_endpoint="http://garage.platform.svc:3900",
        gallery_ephemeral_access_key="AKIA2",
        gallery_ephemeral_secret_key="",
    )
    row = db.query(models.PlatformSettings).first()
    assert row.gallery_ephemeral_access_key == "AKIA2"
    assert row.gallery_ephemeral_secret_key == "SECRET1"

    resp = ps.settings_to_response(row)
    assert "gallery_ephemeral_secret_key" not in resp
    assert resp["gallery_ephemeral_secret_key_configured"] is True


def test_resolve_gallery_ephemeral_creds_requires_fields(db):
    try:
        ps.resolve_gallery_ephemeral_creds(db)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "not fully configured" in str(exc)


def test_resolve_gallery_ephemeral_public_endpoint_optional(db):
    ps.update_settings(
        db,
        default_namespace="platform",
        gallery_ephemeral_bucket="b",
        gallery_ephemeral_endpoint="http://in-cluster:3900",
        gallery_ephemeral_access_key="a",
        gallery_ephemeral_secret_key="s",
    )
    bucket, endpoint, region, ak, sk = ps.resolve_gallery_ephemeral_creds(db)
    assert bucket == "b"
    assert endpoint == "http://in-cluster:3900"
    assert region == "us-east-1"
    assert ak == "a"
    assert sk == "s"
