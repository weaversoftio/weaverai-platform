"""The /api/skills/agent/* surface used by the tool pushed into Open WebUI.

These are the security-load-bearing tests: the allowlist must be enforced per
instance on every call, and a bridge token must not reach the admin surface.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app import models
from app.services import auth_service, skill_catalog as sc
from tests.conftest_skills import make_skill_dir


@pytest.fixture
def bridged(client, catalog_root, tmp_path, db_session):
    """Two published skills, two Open WebUI instances, each with its own token.

    Only 'pdf-forms' is attached to instance A; 'sql-tuning' is attached to B.
    """
    viewer = db_session.query(models.Role).filter(models.Role.name == "viewer").first()
    if viewer is None:
        viewer = models.Role(name="viewer")
        db_session.add(viewer)
        db_session.commit()

    for name in ("pdf-forms", "sql-tuning"):
        src = make_skill_dir(tmp_path / name, name=name)
        info = sc.scan_bundle(src)
        sc.write_catalog_entry(
            name, "0.1.0", info.skill_root, overlay=info.overlay, provenance={}
        )
        sc.write_catalog_entry(
            name, "0.2.0", info.skill_root, overlay=info.overlay, provenance={}
        )
        db_session.add(
            models.SkillEntry(
                name=name,
                version="0.1.0",
                description=info.description,
                source_type="upload",
            )
        )
        db_session.add(
            models.SkillEntry(
                name=name,
                version="0.2.0",
                description=info.description,
                source_type="upload",
            )
        )
    db_session.commit()

    tokens = {}
    for inst_name, skill in (("owui-a", "pdf-forms"), ("owui-b", "sql-tuning")):
        raw = auth_service.generate_service_token()
        st = models.ServiceToken(
            name=f"owui-skills-{inst_name}",
            token_hash=auth_service.hash_token(raw),
            role_id=viewer.id,
        )
        db_session.add(st)
        db_session.flush()
        inst = models.OwuiInstance(name=inst_name, service_token_id=st.id)
        db_session.add(inst)
        db_session.flush()
        db_session.add(models.SkillAttachment(instance_id=inst.id, skill_name=skill))
        tokens[inst_name] = raw
    db_session.commit()
    return tokens


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_agent_list_returns_only_attached_skills(client, bridged):
    body = client.get("/api/skills/agent/list", headers=_auth(bridged["owui-a"])).json()
    assert [s["name"] for s in body["skills"]] == ["pdf-forms"]
    assert body["skills"][0]["description"]
    assert body["skills"][0]["version"] == "0.2.0"  # highest, nothing pinned


def test_each_instance_sees_only_its_own_allowlist(client, bridged):
    a = client.get("/api/skills/agent/list", headers=_auth(bridged["owui-a"])).json()
    b = client.get("/api/skills/agent/list", headers=_auth(bridged["owui-b"])).json()
    assert [s["name"] for s in a["skills"]] == ["pdf-forms"]
    assert [s["name"] for s in b["skills"]] == ["sql-tuning"]


def test_loading_an_unattached_skill_404s(client, bridged):
    """The allowlist is enforced per call, not just on the listing."""
    resp = client.get("/api/skills/agent/sql-tuning", headers=_auth(bridged["owui-a"]))
    assert resp.status_code == 404


def test_reading_a_file_from_an_unattached_skill_404s(client, bridged):
    resp = client.get(
        "/api/skills/agent/sql-tuning/file",
        params={"path": "SKILL.md"},
        headers=_auth(bridged["owui-a"]),
    )
    assert resp.status_code == 404


def test_agent_get_returns_skill_md_and_files(client, bridged):
    body = client.get("/api/skills/agent/pdf-forms", headers=_auth(bridged["owui-a"])).json()
    assert body["name"] == "pdf-forms"
    assert "# pdf-forms" in body["skill_md"]
    paths = {f["path"] for f in body["files"]}
    assert "scripts/fill.py" in paths
    assert all(not f["is_dir"] for f in body["files"])


def test_agent_file_read_rejects_traversal(client, bridged):
    resp = client.get(
        "/api/skills/agent/pdf-forms/file",
        params={"path": "../../etc/passwd"},
        headers=_auth(bridged["owui-a"]),
    )
    assert resp.status_code == 400


def test_pinned_version_wins_over_latest(client, bridged, db_session):
    att = (
        db_session.query(models.SkillAttachment)
        .filter(models.SkillAttachment.skill_name == "pdf-forms")
        .first()
    )
    att.pinned_version = "0.1.0"
    db_session.commit()

    body = client.get("/api/skills/agent/list", headers=_auth(bridged["owui-a"])).json()
    assert body["skills"][0]["version"] == "0.1.0"
    detail = client.get("/api/skills/agent/pdf-forms", headers=_auth(bridged["owui-a"])).json()
    assert detail["version"] == "0.1.0"


def test_disabled_attachment_is_hidden(client, bridged, db_session):
    att = (
        db_session.query(models.SkillAttachment)
        .filter(models.SkillAttachment.skill_name == "pdf-forms")
        .first()
    )
    att.enabled = False
    db_session.commit()

    body = client.get("/api/skills/agent/list", headers=_auth(bridged["owui-a"])).json()
    assert body["skills"] == []
    assert client.get("/api/skills/agent/pdf-forms", headers=_auth(bridged["owui-a"])).status_code == 404


def test_missing_token_401s(client, bridged):
    assert client.get("/api/skills/agent/list").status_code == 401


def test_unknown_token_403s(client, bridged):
    resp = client.get("/api/skills/agent/list", headers=_auth("wpat_totally-made-up"))
    assert resp.status_code == 403


def test_revoked_token_403s(client, bridged, db_session):
    st = (
        db_session.query(models.ServiceToken)
        .filter(models.ServiceToken.name == "owui-skills-owui-a")
        .first()
    )
    st.revoked_at = datetime.now(timezone.utc)
    db_session.commit()
    resp = client.get("/api/skills/agent/list", headers=_auth(bridged["owui-a"]))
    assert resp.status_code == 403


@pytest.mark.parametrize(
    "path",
    ["/api/skills", "/api/skills/sql-tuning", "/api/skills/sql-tuning/tree"],
)
def test_bridge_token_cannot_use_the_admin_surface(client, bridged, path):
    """Otherwise a bridge token could read every skill, bypassing its allowlist."""
    resp = client.get(path, headers=_auth(bridged["owui-a"]))
    assert resp.status_code == 403
    assert "agent endpoints" in resp.json()["detail"]


def test_bridge_token_cannot_read_unattached_skill_via_file_route(client, bridged):
    resp = client.get(
        "/api/skills/sql-tuning/file",
        params={"path": "SKILL.md"},
        headers=_auth(bridged["owui-a"]),
    )
    assert resp.status_code == 403
