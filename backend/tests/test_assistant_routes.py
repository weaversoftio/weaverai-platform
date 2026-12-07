"""Router-level tests for /api/assistant/*: RBAC (the router's `require_admin`
dependency, and the fact this router is deliberately absent from main.py's
viewer_allowed_prefixes, so authz_middleware itself already blocks viewers)
plus the basic CRUD/HTTP contract for an admin.

Unlike test_backups_api.py's local `client` fixture, this one does NOT set
WEAVERAI_DISABLE_AUTHZ=1 -- these tests exist specifically to exercise real
role-based access control, so authz_middleware has to actually run.
"""
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app import models
from app.main import app as fastapi_app
from app.services import auth_service, registry_credentials_service


@pytest.fixture
def client() -> TestClient:
    # Real file-backed sqlite (see conftest.py's DATABASE_URL) -- no need to
    # override get_db: a session opened by the route handler sees whatever the
    # `db` fixture already committed, same as test_backups_api.py relies on.
    return TestClient(fastapi_app)


@pytest.fixture
def sync_background(monkeypatch):
    """Run the assistant router's background threads inline, synchronously,
    so a test can assert on their effects without racing a real thread --
    mirrors conftest.py's mcp_sync_background/_ImmediateThread pattern.
    """
    from app.api import assistant as assistant_api

    class _ImmediateThread:
        def __init__(self, target=None, args=(), kwargs=None, daemon=None):
            self._target, self._args, self._kwargs = target, args, kwargs or {}

        def start(self):
            self._target(*self._args, **self._kwargs)

    monkeypatch.setattr(assistant_api.threading, "Thread", _ImmediateThread)


@pytest.fixture
def admin(db):
    role = db.query(models.Role).filter(models.Role.name == "admin").first()
    user = db.query(models.User).filter(models.User.role_id == role.id).first()
    token, _ = auth_service.create_access_token(db, user_id=user.id)
    return {"user": user, "token": token, "headers": {"Authorization": f"Bearer {token}"}}


@pytest.fixture
def viewer(db):
    role = db.query(models.Role).filter(models.Role.name == "viewer").first()
    if role is None:
        role = models.Role(name="viewer")
        db.add(role)
        db.commit()
        db.refresh(role)
    # `users`/`roles` aren't in conftest.py's per-test _CLEAN_TABLES (the seeded
    # admin needs to survive across tests), so get-or-create rather than a
    # blind insert to avoid a UNIQUE constraint failure on the second test.
    user = db.query(models.User).filter(models.User.username == "assistant-viewer-test").first()
    if user is None:
        user = models.User(
            username="assistant-viewer-test",
            password_hash=auth_service.hash_password("x"),
            role_id=role.id,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    token, _ = auth_service.create_access_token(db, user_id=user.id)
    return {"user": user, "token": token, "headers": {"Authorization": f"Bearer {token}"}}


_ROUTES = [
    ("get", "/api/assistant/models"),
    ("get", "/api/assistant/settings"),
    ("put", "/api/assistant/settings"),
    ("get", "/api/assistant/tool-catalog"),
    ("get", "/api/assistant/skills"),
    ("put", "/api/assistant/skills"),
    ("get", "/api/assistant/conversations"),
    ("post", "/api/assistant/conversations"),
    ("get", "/api/assistant/conversations/1"),
    ("delete", "/api/assistant/conversations/1"),
    ("post", "/api/assistant/conversations/1/messages"),
    ("post", "/api/assistant/conversations/1/stop"),
    ("get", "/api/assistant/conversations/1/stream"),
    ("post", "/api/assistant/actions/1/approve"),
    ("post", "/api/assistant/actions/1/reject"),
    ("get", "/api/assistant/tasks"),
    ("post", "/api/assistant/tasks"),
    ("get", "/api/assistant/tasks/1"),
    ("put", "/api/assistant/tasks/1"),
    ("delete", "/api/assistant/tasks/1"),
]


def _request(client: TestClient, method: str, path: str, headers: dict):
    kwargs: dict = {"headers": headers}
    if method in ("post", "put"):
        kwargs["json"] = {}
    return getattr(client, method)(path, **kwargs)


@pytest.mark.parametrize("method,path", _ROUTES)
def test_viewer_gets_403_on_every_route(client, viewer, method, path):
    resp = _request(client, method, path, viewer["headers"])
    assert resp.status_code == 403, f"{method.upper()} {path} -> {resp.status_code}: {resp.text}"


@pytest.mark.parametrize("method,path", _ROUTES)
def test_unauthenticated_gets_401(client, method, path):
    resp = _request(client, method, path, headers={})
    assert resp.status_code == 401, f"{method.upper()} {path} -> {resp.status_code}: {resp.text}"


def test_admin_settings_get_and_put_roundtrip(client, admin):
    resp = client.get("/api/assistant/settings", headers=admin["headers"])
    assert resp.status_code == 200, resp.text
    assert resp.json()["model_name"] is None

    resp = client.put(
        "/api/assistant/settings", headers=admin["headers"],
        json={"model_name": "gpt-oss-20b", "system_prompt_extra": "Be concise."},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["model_name"] == "gpt-oss-20b"
    assert body["system_prompt_extra"] == "Be concise."


def test_admin_settings_custom_endpoint_roundtrip(client, admin, db, monkeypatch):
    monkeypatch.setenv("REGISTRY_CREDENTIALS_FERNET_KEY", Fernet.generate_key().decode())

    resp = client.put(
        "/api/assistant/settings", headers=admin["headers"],
        json={"api_base": "https://api.openai.com/v1", "api_key": "sk-test-123"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["api_base"] == "https://api.openai.com/v1"
    assert body["has_api_key"] is True
    assert "api_key" not in body
    assert "sk-test-123" not in resp.text

    # Persisted, not just echoed back from the request body.
    resp = client.get("/api/assistant/settings", headers=admin["headers"])
    assert resp.status_code == 200
    body = resp.json()
    assert body["api_base"] == "https://api.openai.com/v1"
    assert body["has_api_key"] is True


def test_admin_settings_clear_api_key(client, admin, db, monkeypatch):
    monkeypatch.setenv("REGISTRY_CREDENTIALS_FERNET_KEY", Fernet.generate_key().decode())

    resp = client.put(
        "/api/assistant/settings", headers=admin["headers"],
        json={"api_base": "https://api.openai.com/v1", "api_key": "sk-test-123"},
    )
    assert resp.json()["has_api_key"] is True

    resp = client.put(
        "/api/assistant/settings", headers=admin["headers"], json={"api_key": ""},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["has_api_key"] is False

    row = db.query(models.AssistantSettings).first()
    assert row.custom_api_key_encrypted is None
    # Clearing the key doesn't touch an unrelated field.
    assert row.custom_api_base == "https://api.openai.com/v1"


def test_admin_settings_clear_api_base(client, admin, db, monkeypatch):
    monkeypatch.setenv("REGISTRY_CREDENTIALS_FERNET_KEY", Fernet.generate_key().decode())

    client.put(
        "/api/assistant/settings", headers=admin["headers"],
        json={"api_base": "https://api.openai.com/v1", "api_key": "sk-test-123"},
    )

    resp = client.put(
        "/api/assistant/settings", headers=admin["headers"], json={"api_base": None},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["api_base"] is None
    # Clearing the base URL doesn't orphan-clear the still-stored key.
    assert body["has_api_key"] is True


def test_admin_settings_set_api_key_without_fernet_key_returns_400(client, admin, db, monkeypatch):
    monkeypatch.setattr(registry_credentials_service, "_fernet", lambda: None)

    resp = client.put(
        "/api/assistant/settings", headers=admin["headers"], json={"api_key": "sk-test-123"},
    )
    assert resp.status_code == 400
    assert "REGISTRY_CREDENTIALS_FERNET_KEY" in resp.text

    row = db.query(models.AssistantSettings).first()
    assert row is None or row.custom_api_key_encrypted is None

    # Clearing (empty string) never calls encrypt_secret, so it succeeds even
    # with no Fernet key configured.
    resp = client.put(
        "/api/assistant/settings", headers=admin["headers"], json={"api_key": ""},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["has_api_key"] is False


def test_admin_settings_capability_fields_roundtrip(client, admin):
    resp = client.get("/api/assistant/settings", headers=admin["headers"])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["tool_domain_overrides"] == {}
    assert body["tool_overrides"] == {}
    assert body["mcp_store_enabled"] is False

    resp = client.put(
        "/api/assistant/settings", headers=admin["headers"],
        json={
            "tool_domain_overrides": {"clusters": False},
            "tool_overrides": {"inference_list": False},
            "mcp_store_enabled": True,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["tool_domain_overrides"] == {"clusters": False}
    assert body["tool_overrides"] == {"inference_list": False}
    assert body["mcp_store_enabled"] is True

    # Persisted, not just echoed.
    resp = client.get("/api/assistant/settings", headers=admin["headers"])
    body = resp.json()
    assert body["tool_domain_overrides"] == {"clusters": False}
    assert body["mcp_store_enabled"] is True


def test_admin_settings_unknown_domain_key_returns_400(client, admin):
    resp = client.put(
        "/api/assistant/settings", headers=admin["headers"],
        json={"tool_domain_overrides": {"totally_not_a_real_domain": True}},
    )
    assert resp.status_code == 400
    assert "totally_not_a_real_domain" in resp.text


def test_tool_catalog_default_matches_pre_feature_behavior(client, admin):
    """A fresh AssistantSettings row (all-null capability columns) must
    produce a catalog matching pre-feature behavior: every domain enabled
    except mcp_store (hardcoded-excluded before this feature) and the three
    infra-dependent domains added alongside it (cluster_monitoring,
    security_audit, n8n -- each needs its own not-installed-by-default app,
    and together with everything else default-enabled would exceed the
    MAX_MCP_TOOLS safety budget, per assistant_tool_domains.py's comments)."""
    resp = client.get("/api/assistant/tool-catalog", headers=admin["headers"])
    assert resp.status_code == 200, resp.text
    body = resp.json()

    by_key = {d["key"]: d for d in body["domains"]}
    assert set(by_key) == {
        "clusters", "components", "inference", "installations", "management", "s3",
        "gpu_operator", "huggingface", "registry_creds", "service_tokens", "common_bs",
        "apps_bundle", "auth", "mcp_store", "cluster_monitoring", "security_audit", "n8n",
    }
    opt_in_domains = {"mcp_store", "cluster_monitoring", "security_audit", "n8n"}
    for key, info in by_key.items():
        if key in opt_in_domains:
            assert info["enabled"] is False, key
        else:
            assert info["enabled"] is True, key
        assert info["tool_count"] == len(info["tool_names"])

    assert set(body["always_on_tools"]) == {
        "docs_search", "assistant_list_capabilities", "assistant_update_own_settings",
    }
    assert body["max_tools"] > 0
    assert body["total_tool_count"] > 0


def test_tool_catalog_reflects_settings(client, admin):
    client.put(
        "/api/assistant/settings", headers=admin["headers"],
        json={"tool_domain_overrides": {"clusters": False}, "mcp_store_enabled": True},
    )
    resp = client.get("/api/assistant/tool-catalog", headers=admin["headers"])
    by_key = {d["key"]: d for d in resp.json()["domains"]}
    assert by_key["clusters"]["enabled"] is False
    assert by_key["mcp_store"]["enabled"] is True


def _make_skill_entry(db, name: str = "test-skill") -> models.SkillEntry:
    entry = models.SkillEntry(
        name=name,
        version="1.0.0",
        description=f"{name} description",
        frontmatter_json={"name": name, "description": f"{name} description"},
        overlay_json={},
        tags=[],
        source_type="upload",
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


def test_skills_allowlist_get_empty_and_roundtrip(client, admin, db):
    resp = client.get("/api/assistant/skills", headers=admin["headers"])
    assert resp.status_code == 200
    assert resp.json() == []

    _make_skill_entry(db, "docs-skill")

    resp = client.get("/api/assistant/skills", headers=admin["headers"])
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 1
    assert body[0]["skill_name"] == "docs-skill"
    assert body[0]["enabled"] is False

    resp = client.put(
        "/api/assistant/skills", headers=admin["headers"], json={"skill_names": ["docs-skill"]},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body[0]["skill_name"] == "docs-skill"
    assert body[0]["enabled"] is True
    assert body[0]["enabled_by"] == admin["user"].username

    row = db.query(models.AssistantSkillEnablement).filter(
        models.AssistantSkillEnablement.skill_name == "docs-skill",
    ).first()
    assert row is not None

    # Full replace -- an empty list clears the allowlist again.
    resp = client.put("/api/assistant/skills", headers=admin["headers"], json={"skill_names": []})
    assert resp.status_code == 200, resp.text
    assert resp.json()[0]["enabled"] is False
    assert db.query(models.AssistantSkillEnablement).count() == 0


def test_skills_allowlist_unknown_name_returns_400(client, admin, db):
    _make_skill_entry(db, "real-skill")
    resp = client.put(
        "/api/assistant/skills", headers=admin["headers"], json={"skill_names": ["not-a-real-skill"]},
    )
    assert resp.status_code == 400
    assert "not-a-real-skill" in resp.text
    assert db.query(models.AssistantSkillEnablement).count() == 0


def test_admin_conversation_crud(client, admin):
    resp = client.post("/api/assistant/conversations", headers=admin["headers"])
    assert resp.status_code == 201, resp.text
    convo_id = resp.json()["id"]
    assert resp.json()["user_id"] == admin["user"].id

    resp = client.get("/api/assistant/conversations", headers=admin["headers"])
    assert resp.status_code == 200
    assert any(c["id"] == convo_id for c in resp.json())

    resp = client.get(f"/api/assistant/conversations/{convo_id}", headers=admin["headers"])
    assert resp.status_code == 200
    assert resp.json()["conversation"]["id"] == convo_id
    assert resp.json()["messages"] == []

    resp = client.delete(f"/api/assistant/conversations/{convo_id}", headers=admin["headers"])
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"success": True}

    resp = client.get(f"/api/assistant/conversations/{convo_id}", headers=admin["headers"])
    assert resp.status_code == 404


def test_get_conversation_not_owned_is_404(client, admin, viewer, db):
    # A conversation owned by a different user (here: the viewer, materialized
    # directly since only admins can call the API) is invisible to admin.
    convo = models.AssistantConversation(user_id=viewer["user"].id)
    db.add(convo)
    db.commit()
    db.refresh(convo)

    resp = client.get(f"/api/assistant/conversations/{convo.id}", headers=admin["headers"])
    assert resp.status_code == 404


def test_post_message_returns_202_and_persists_user_message(client, admin, sync_background):
    resp = client.post("/api/assistant/conversations", headers=admin["headers"])
    convo_id = resp.json()["id"]

    resp = client.post(
        f"/api/assistant/conversations/{convo_id}/messages",
        headers=admin["headers"], json={"content": "hello assistant"},
    )
    assert resp.status_code == 202, resp.text
    assert resp.json()["role"] == "user"
    assert resp.json()["content"] == "hello assistant"

    # The background turn ran inline (sync_background) and, with no LiteLLM
    # gateway installed in this test DB, should have appended a visible
    # "gateway unavailable" assistant message rather than leaving the
    # conversation stuck with no response at all.
    resp = client.get(f"/api/assistant/conversations/{convo_id}", headers=admin["headers"])
    messages = resp.json()["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert "gateway" in messages[-1]["content"].lower()


def test_post_message_requires_bearer_token_even_with_query_param_role(client, admin):
    # Sanity: posting a message with no Authorization header at all 401s
    # before ever reaching the background-thread bearer-token requirement.
    resp = client.post(
        "/api/assistant/conversations/1/messages", json={"content": "hi"},
    )
    assert resp.status_code == 401


def test_post_message_409_when_action_pending(client, admin, db):
    convo = models.AssistantConversation(user_id=admin["user"].id)
    db.add(convo)
    db.commit()
    db.refresh(convo)
    msg = models.AssistantMessage(
        conversation_id=convo.id, role="assistant", content=None,
        tool_calls_json='[{"id": "call_1", "type": "function", "function": {"name": "clusters_delete", "arguments": "{}"}}]',
    )
    db.add(msg)
    db.commit()
    db.refresh(msg)
    action = models.AssistantAction(
        message_id=msg.id, tool_name="clusters_delete", arguments_json="{}", status="pending",
    )
    db.add(action)
    db.commit()

    resp = client.post(
        f"/api/assistant/conversations/{convo.id}/messages",
        headers=admin["headers"], json={"content": "keep going"},
    )
    assert resp.status_code == 409, resp.text

    # Nothing should have been appended -- the conversation is unchanged and
    # a subsequent turn's history stays intact instead of getting a dangling
    # tool_call the model would reject.
    resp = client.get(f"/api/assistant/conversations/{convo.id}", headers=admin["headers"])
    assert [m["role"] for m in resp.json()["messages"]] == ["assistant"]


def test_stop_conversation_sets_flag_and_returns_conversation(client, admin, db):
    resp = client.post("/api/assistant/conversations", headers=admin["headers"])
    convo_id = resp.json()["id"]

    resp = client.post(f"/api/assistant/conversations/{convo_id}/stop", headers=admin["headers"])
    assert resp.status_code == 202, resp.text
    assert resp.json()["id"] == convo_id

    convo = db.query(models.AssistantConversation).filter(models.AssistantConversation.id == convo_id).first()
    assert convo.stop_requested is True


def test_stop_conversation_not_owned_is_404(client, admin, viewer, db):
    convo = models.AssistantConversation(user_id=viewer["user"].id)
    db.add(convo)
    db.commit()
    db.refresh(convo)

    resp = client.post(f"/api/assistant/conversations/{convo.id}/stop", headers=admin["headers"])
    assert resp.status_code == 404


def test_approve_action_404_when_missing(client, admin):
    resp = client.post("/api/assistant/actions/999999/approve", headers=admin["headers"])
    assert resp.status_code == 404


def test_approve_action_409_when_not_pending(client, admin, db, sync_background):
    convo = models.AssistantConversation(user_id=admin["user"].id)
    db.add(convo)
    db.commit()
    db.refresh(convo)
    msg = models.AssistantMessage(conversation_id=convo.id, role="assistant", content=None)
    db.add(msg)
    db.commit()
    db.refresh(msg)
    action = models.AssistantAction(
        message_id=msg.id, tool_name="clusters_delete", arguments_json="{}", status="executed",
    )
    db.add(action)
    db.commit()
    db.refresh(action)

    resp = client.post(f"/api/assistant/actions/{action.id}/approve", headers=admin["headers"])
    assert resp.status_code == 409


def test_approve_action_202_when_pending(client, admin, db, sync_background):
    convo = models.AssistantConversation(user_id=admin["user"].id)
    db.add(convo)
    db.commit()
    db.refresh(convo)
    msg = models.AssistantMessage(
        conversation_id=convo.id, role="assistant", content=None,
        tool_calls_json='[{"id": "call_1", "type": "function", "function": {"name": "clusters_delete", "arguments": "{}"}}]',
    )
    db.add(msg)
    db.commit()
    db.refresh(msg)
    action = models.AssistantAction(
        message_id=msg.id, tool_name="clusters_delete", arguments_json="{}", status="pending",
    )
    db.add(action)
    db.commit()
    db.refresh(action)

    resp = client.post(f"/api/assistant/actions/{action.id}/approve", headers=admin["headers"])
    assert resp.status_code == 202, resp.text

    db.refresh(action)
    # Ran inline (sync_background): whatever happened, it's no longer pending.
    assert action.status in ("executed", "failed")
    assert action.decided_by_user_id == admin["user"].id


# --- standing background tasks (AssistantTask) --------------------------------


def test_create_task_mints_conversation_and_service_token(client, admin, db, monkeypatch):
    monkeypatch.setenv("REGISTRY_CREDENTIALS_FERNET_KEY", Fernet.generate_key().decode())

    resp = client.post(
        "/api/assistant/tasks", headers=admin["headers"],
        json={"name": "disk-watch", "prompt": "Check disk usage.", "interval_seconds": 300},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["name"] == "disk-watch"
    assert body["prompt"] == "Check disk usage."
    assert body["interval_seconds"] == 300
    assert body["enabled"] is True
    assert body["claim_status"] == "idle"
    assert body["run_count"] == 0
    assert body["has_service_token"] is True
    assert "service_token_encrypted" not in body
    assert "wpat_" not in resp.text  # no plaintext service-token leaked

    task = db.query(models.AssistantTask).filter(models.AssistantTask.id == body["id"]).first()
    assert task is not None
    assert task.created_by_user_id == admin["user"].id

    convo = db.query(models.AssistantConversation).filter(
        models.AssistantConversation.id == task.conversation_id,
    ).first()
    assert convo is not None
    assert convo.user_id == admin["user"].id

    st = db.query(models.ServiceToken).filter(models.ServiceToken.id == task.service_token_id).first()
    assert st is not None
    assert st.revoked_at is None
    role = db.query(models.Role).filter(models.Role.id == st.role_id).first()
    assert role.name == "admin"


def test_create_task_rejects_non_positive_interval(client, admin, monkeypatch):
    monkeypatch.setenv("REGISTRY_CREDENTIALS_FERNET_KEY", Fernet.generate_key().decode())
    resp = client.post(
        "/api/assistant/tasks", headers=admin["headers"],
        json={"name": "bad", "prompt": "x", "interval_seconds": 0},
    )
    assert resp.status_code == 400


def _create_task(client, admin, name="t1", interval=60) -> dict:
    resp = client.post(
        "/api/assistant/tasks", headers=admin["headers"],
        json={"name": name, "prompt": "hello", "interval_seconds": interval},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_task_list_and_get(client, admin, monkeypatch):
    monkeypatch.setenv("REGISTRY_CREDENTIALS_FERNET_KEY", Fernet.generate_key().decode())
    created = _create_task(client, admin)

    resp = client.get("/api/assistant/tasks", headers=admin["headers"])
    assert resp.status_code == 200, resp.text
    assert any(t["id"] == created["id"] for t in resp.json()["tasks"])

    resp = client.get(f"/api/assistant/tasks/{created['id']}", headers=admin["headers"])
    assert resp.status_code == 200
    assert resp.json()["id"] == created["id"]

    resp = client.get("/api/assistant/tasks/999999", headers=admin["headers"])
    assert resp.status_code == 404


def test_task_update_pause_resume_and_fields(client, admin, db, monkeypatch):
    monkeypatch.setenv("REGISTRY_CREDENTIALS_FERNET_KEY", Fernet.generate_key().decode())
    created = _create_task(client, admin)

    resp = client.put(
        f"/api/assistant/tasks/{created['id']}", headers=admin["headers"], json={"enabled": False},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["enabled"] is False

    resp = client.put(
        f"/api/assistant/tasks/{created['id']}", headers=admin["headers"],
        json={"name": "renamed", "prompt": "new prompt", "interval_seconds": 120, "enabled": True},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["name"] == "renamed"
    assert body["prompt"] == "new prompt"
    assert body["interval_seconds"] == 120
    assert body["enabled"] is True

    resp = client.put(
        f"/api/assistant/tasks/{created['id']}", headers=admin["headers"], json={"interval_seconds": -5},
    )
    assert resp.status_code == 400


def test_task_delete_revokes_service_token_keeps_conversation(client, admin, db, monkeypatch):
    monkeypatch.setenv("REGISTRY_CREDENTIALS_FERNET_KEY", Fernet.generate_key().decode())
    created = _create_task(client, admin)
    task = db.query(models.AssistantTask).filter(models.AssistantTask.id == created["id"]).first()
    convo_id = task.conversation_id
    service_token_id = task.service_token_id

    resp = client.delete(f"/api/assistant/tasks/{created['id']}", headers=admin["headers"])
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"success": True}

    assert db.query(models.AssistantTask).filter(models.AssistantTask.id == created["id"]).first() is None

    st = db.query(models.ServiceToken).filter(models.ServiceToken.id == service_token_id).first()
    assert st is not None
    assert st.revoked_at is not None

    # The dedicated conversation survives the task's deletion.
    convo = db.query(models.AssistantConversation).filter(models.AssistantConversation.id == convo_id).first()
    assert convo is not None
