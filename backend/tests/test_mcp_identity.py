"""X-WAIP-Identity: the signed caller identity the MCP proxy sends to in-cluster MCP servers."""
import json
from types import SimpleNamespace

import httpx
import jwt
import pytest
import respx
from jwt.algorithms import RSAAlgorithm

from app import models
from app.services import auth_service, identity_assertion
from app.services.identity_assertion import CallerIdentity


def _request(token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return SimpleNamespace(headers=headers, method="POST", url=SimpleNamespace(path="/api/mcp-proxy/x/"), query_params={})


def _role(db, name="admin"):
    role = db.query(models.Role).filter(models.Role.name == name).first()
    if not role:
        role = models.Role(name=name)
        db.add(role)
        db.commit()
    return role


def _service_token(db, plaintext, owner=None):
    role = _role(db)
    st = models.ServiceToken(
        name="t", token_hash=auth_service.hash_token(plaintext), role_id=role.id, owner_username=owner,
    )
    db.add(st)
    db.commit()
    return st


def _verify(db, token, audience):
    keys = {k["kid"]: k for k in identity_assertion.jwks(db)["keys"]}
    kid = jwt.get_unverified_header(token)["kid"]
    public = RSAAlgorithm.from_jwk(json.dumps(keys[kid]))
    return jwt.decode(token, public, algorithms=["RS256"], audience=audience, issuer="weaverai-platform")


def test_identity_of_keycloak_session_and_bearer_claims(db_session):
    session = models.Session(id="s1", user_sub="kc-1", username="alice", email="alice@example.com", role="viewer")
    assert identity_assertion.identity_of(session, _request(), db_session) == CallerIdentity("alice", "alice@example.com")
    claims = {"sub": "kc-2", "preferred_username": "bob", "email": "bob@example.com"}
    assert identity_assertion.identity_of(claims, _request(), db_session) == CallerIdentity("bob", "bob@example.com")


def test_identity_of_service_token_is_its_recorded_owner_not_the_resolved_user(db_session):
    """A service token resolves to *some* user with its role; only the recorded owner is trusted."""
    first_admin = models.User(username="admin", password_hash="x", role_id=_role(db_session).id)
    _service_token(db_session, "wpat_owned", owner="alice")
    _service_token(db_session, "wpat_legacy", owner=None)
    assert identity_assertion.identity_of(first_admin, _request("wpat_owned"), db_session) == CallerIdentity("alice")
    assert identity_assertion.identity_of(first_admin, _request("wpat_legacy"), db_session) is None


def test_identity_of_local_access_token_is_its_user(db_session):
    user = models.User(username="ops", email="ops@example.com", password_hash="x", role_id=_role(db_session).id)
    assert identity_assertion.identity_of(user, _request("opaque-access-token"), db_session) == CallerIdentity("ops", "ops@example.com")
    assert identity_assertion.identity_of(user, _request(), db_session) is None
    assert identity_assertion.identity_of(None, _request(), db_session) is None


def test_minted_assertion_verifies_against_jwks_and_is_audience_bound(db_session):
    token = identity_assertion.mint(db_session, CallerIdentity("alice", "alice@example.com"), "mcp:memory-mcp")
    claims = _verify(db_session, token, "mcp:memory-mcp")
    assert claims["sub"] == claims["preferred_username"] == "alice"
    assert claims["email"] == "alice@example.com"
    assert 0 < claims["exp"] - claims["iat"] <= identity_assertion.ASSERTION_TTL_SECONDS
    with pytest.raises(jwt.InvalidAudienceError):
        _verify(db_session, token, "mcp:some-other-mcp")
    # The key is generated once and reused.
    identity_assertion.mint(db_session, CallerIdentity("bob"), "mcp:memory-mcp")
    assert db_session.query(models.SigningKey).count() == 1


def test_jwks_endpoint_is_public(client, db_session):
    identity_assertion.mint(db_session, CallerIdentity("alice"), "mcp:x")
    resp = client.get("/api/auth/jwks.json")
    assert resp.status_code == 200
    (key,) = resp.json()["keys"]
    assert key["kty"] == "RSA" and key["alg"] == "RS256" and key["use"] == "sig" and "d" not in key


def _install(client, monkeypatch, name, kind, upstream=None):
    from app.services import mcp_catalog, mcp_introspect

    async def _no_tools(*a, **kw):
        return []

    monkeypatch.setattr(mcp_introspect, "fetch_tools", _no_tools)
    if kind == "external":
        client.post("/api/mcp/publish-external", json={
            "name": name, "version": "0.1.0", "upstream_url": upstream,
            "manifest": {"transport": "http", "public": True},
        })
    else:
        client.post("/api/mcp/publish", json={
            "name": name, "version": "0.1.0",
            "manifest": {"kind": "http", "transport": "http", "image": "x", "public": True},
        })
        monkeypatch.setattr(mcp_catalog, "dispatch_install", lambda *a, **kw: ("http://svc.test", "ready"))
    client.post(f"/api/mcp/{name}/install")


def test_proxy_sends_signed_identity_and_drops_spoofed_headers(
    client, monkeypatch, catalog_root, mcp_sync_background, db_session
):
    _install(client, monkeypatch, "memory-mcp", "http")
    monkeypatch.setattr(identity_assertion, "identity_of", lambda *a, **kw: CallerIdentity("alice", "alice@example.com"))

    with respx.mock(base_url="http://svc.test") as r:
        route = r.post("/mcp").mock(return_value=httpx.Response(200, json={"ok": True}))
        resp = client.post(
            "/api/mcp-proxy/memory-mcp/",
            json={"method": "tools/list"},
            headers={"X-WAIP-Identity": "forged", "X-WAIP-User": "mallory", "X-Memory-User-Key": "kept"},
        )
        assert resp.status_code == 200
        sent = route.calls.last.request.headers
        assert sent["x-memory-user-key"] == "kept"
        assert "x-waip-user" not in sent
        assert sent["x-waip-identity"] != "forged"
        claims = _verify(db_session, sent["x-waip-identity"], "mcp:memory-mcp")
        assert claims["sub"] == "alice"


def test_proxy_sends_no_identity_for_anonymous_callers(client, monkeypatch, catalog_root, mcp_sync_background):
    _install(client, monkeypatch, "memory-mcp", "http")
    with respx.mock(base_url="http://svc.test") as r:
        route = r.post("/mcp").mock(return_value=httpx.Response(200, json={"ok": True}))
        client.post("/api/mcp-proxy/memory-mcp/", json={}, headers={"X-WAIP-Identity": "forged"})
        assert "x-waip-identity" not in route.calls.last.request.headers


def test_proxy_never_sends_identity_to_external_upstreams(client, monkeypatch, catalog_root):
    _install(client, monkeypatch, "ctx7", "external", upstream="https://up.test/mcp")
    monkeypatch.setattr(identity_assertion, "identity_of", lambda *a, **kw: CallerIdentity("alice"))
    with respx.mock(base_url="https://up.test") as r:
        route = r.post("/mcp").mock(return_value=httpx.Response(200, json={"ok": True}))
        client.post("/api/mcp-proxy/ctx7/", json={}, headers={"X-WAIP-Identity": "forged"})
        assert "x-waip-identity" not in route.calls.last.request.headers


def test_service_token_records_the_real_caller_as_owner(client, db_session, monkeypatch):
    """With Keycloak, get_current_user maps every admin session to the first admin's row,
    so the token's owner must come from the session itself."""
    from app.api import auth as auth_api
    from app.main import app as fastapi_app

    _role(db_session)
    first_admin = models.User(username="admin", password_hash="x", role_id=_role(db_session).id)
    db_session.add(first_admin)
    db_session.commit()
    session = models.Session(id="s1", user_sub="kc-1", username="alice", email="alice@example.com", role="admin")
    monkeypatch.setattr(auth_api, "_get_current_user_from_request", lambda request, db: (session, "session"))
    fastapi_app.dependency_overrides[auth_api.get_current_user] = lambda: first_admin
    try:
        resp = client.post("/api/auth/tokens", json={"name": "mcp-memory-mcp-connection", "role": "admin"})
    finally:
        fastapi_app.dependency_overrides.pop(auth_api.get_current_user, None)
    assert resp.status_code == 200
    assert resp.json()["owner_username"] == "alice"
    st = db_session.query(models.ServiceToken).one()
    assert (st.owner_username, st.owner_email, st.created_by_user_id) == ("alice", "alice@example.com", first_admin.id)
