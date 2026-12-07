import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, inspect, text

from app import models, schemas
from app.api import component_helpers as ch
from app.services.credentials_link import (
    catalog_default,
    credentials_fields,
    validate_credentials_url,
)

VAULT = "https://vaultwarden.platform.example.com/#/vault?search=litellm&itemId=fa15&action=view"


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_empty_means_cleared(raw):
    assert validate_credentials_url(raw) is None


def test_valid_https_url_is_kept_and_trimmed():
    assert validate_credentials_url(f"  {VAULT}  ") == VAULT


@pytest.mark.parametrize(
    "raw",
    [
        "http://vault.example.com/x",
        "javascript:alert(1)",
        "ftp://vault.example.com",
        "https://",
        "vault.example.com/x",
        "https://user:pw@vault.example.com/x",
        "https://vault.example.com/a b",
        "https://vault.example.com/a\nb",
        "https://vault.example.com/" + "a" * 2100,
    ],
)
def test_invalid_urls_are_rejected(raw):
    with pytest.raises(ValueError):
        validate_credentials_url(raw)


def test_catalog_default_ignores_bad_values():
    assert catalog_default(VAULT) == VAULT
    assert catalog_default("http://nope") is None
    assert catalog_default(123) is None
    assert catalog_default(None) is None


def test_override_beats_catalog_beats_nothing():
    assert credentials_fields("https://cat", "https://over") == {
        "credentials_url": "https://over",
        "credentials_url_source": "override",
    }
    assert credentials_fields("https://cat", None)["credentials_url_source"] == "catalog"
    assert credentials_fields(None, None) == {"credentials_url": None, "credentials_url_source": None}


def _info(name):
    return {"name": name, "version": "1.0", "description": "d", "credentials_url": "https://cat.example.com/x"}


def test_set_override_persists_and_clear_reverts_to_catalog(db_session):
    body = schemas.CredentialsUrlUpdate(url=VAULT)
    out = ch.set_credentials_url_helper("litellm", body, db_session, "gateway", _info)
    assert out.credentials_url == VAULT and out.credentials_url_source == "override"
    row = db_session.query(models.InfrastructureComponent).filter_by(name="litellm").one()
    assert row.credentials_url == VAULT

    out = ch.set_credentials_url_helper(
        "litellm", schemas.CredentialsUrlUpdate(url=""), db_session, "gateway", _info
    )
    assert out.credentials_url == "https://cat.example.com/x"
    assert out.credentials_url_source == "catalog"
    assert db_session.query(models.InfrastructureComponent).filter_by(name="litellm").one().credentials_url is None


def test_set_rejects_invalid_url_and_unknown_component(db_session):
    with pytest.raises(HTTPException) as bad:
        ch.set_credentials_url_helper(
            "litellm", schemas.CredentialsUrlUpdate(url="http://x"), db_session, "gateway", _info
        )
    assert bad.value.status_code == 400
    with pytest.raises(HTTPException) as missing:
        ch.set_credentials_url_helper(
            "nope", schemas.CredentialsUrlUpdate(url=VAULT), db_session, "gateway", lambda n: None
        )
    assert missing.value.status_code == 404


def test_list_response_includes_effective_link(db_session, monkeypatch):
    db_session.add(models.InfrastructureComponent(name="a", version="1", credentials_url="https://over.example.com/x"))
    db_session.commit()
    comps = [
        {"name": "a", "version": "1", "credentials_url": "https://cat.example.com/x"},
        {"name": "b", "version": "1", "credentials_url": "https://cat.example.com/b"},
        {"name": "c", "version": "1"},
    ]
    monkeypatch.setattr(ch.component_service, "get_component_status", lambda *a, **k: "available")
    out = {
        c.name: c
        for c in ch.get_components_helper(
            db_session, "gateway", lambda: comps, lambda n: None, lambda n: {}
        )
    }
    assert (out["a"].credentials_url, out["a"].credentials_url_source) == ("https://over.example.com/x", "override")
    assert out["b"].credentials_url_source == "catalog"
    assert out["c"].credentials_url is None


def test_existing_database_gets_the_new_column(tmp_path, monkeypatch):
    """init_db() must add credentials_url to a DB created before this column existed."""
    from app import database

    url = f"sqlite:///{tmp_path}/old.db"
    eng = create_engine(url, connect_args={"check_same_thread": False})
    with eng.connect() as conn:
        conn.execute(text(
            "CREATE TABLE infrastructure_components (id INTEGER PRIMARY KEY, name VARCHAR NOT NULL, "
            "version VARCHAR NOT NULL, description VARCHAR, status VARCHAR NOT NULL, namespace VARCHAR, "
            "installed_at DATETIME, created_at DATETIME)"
        ))
        conn.commit()
    monkeypatch.setattr(database, "engine", eng)
    database.init_db()
    cols = {c["name"] for c in inspect(eng).get_columns("infrastructure_components")}
    assert "credentials_url" in cols
