"""API tests for /api/skills: upload -> preview -> import, listing, delete, overlay."""
from __future__ import annotations

import pytest

from app import models
from app.services import skill_catalog as sc
from tests.conftest_skills import make_skill_dir, make_skill_tar


def _upload(client, tar_path, filename="pdf-forms.tar.gz"):
    with tar_path.open("rb") as fh:
        return client.post(
            "/api/skills/upload", files={"file": (filename, fh, "application/gzip")}
        )


def _publish(client, tmp_path, name="pdf-forms", **kwargs):
    tar_path = make_skill_tar(tmp_path / name, name=name, **kwargs)
    preview = _upload(client, tar_path, f"{name}.tar.gz")
    assert preview.status_code == 200, preview.text
    token = preview.json()["staging_token"]
    resp = client.post("/api/skills/import", json={"staging_token": token})
    assert resp.status_code == 200, resp.text
    return resp.json()


# --- upload + import ------------------------------------------------------

def test_upload_returns_preview_without_publishing(client, catalog_root, tmp_path):
    tar_path = make_skill_tar(tmp_path)
    resp = _upload(client, tar_path)
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["name"] == "pdf-forms"
    assert body["version"] == "0.1.0"
    assert body["staging_token"]
    assert "# pdf-forms" in body["skill_md"]
    paths = {f["path"] for f in body["file_tree"]}
    assert {"SKILL.md", "scripts/fill.py", "references/notes.md"} <= paths
    assert any("scripts/" in w for w in body["warnings"])

    # Nothing published yet — the review step is the gate.
    assert client.get("/api/skills").json() == []


def test_import_publishes_the_staged_bundle(client, catalog_root, tmp_path):
    detail = _publish(client, tmp_path)
    assert detail["name"] == "pdf-forms"
    assert detail["version"] == "0.1.0"
    assert detail["source_type"] == "upload"
    assert sc.list_versions("pdf-forms") == ["0.1.0"]

    listed = client.get("/api/skills").json()
    assert [s["name"] for s in listed] == ["pdf-forms"]
    assert listed[0]["attached_count"] == 0


def test_reimporting_the_same_version_conflicts(client, catalog_root, tmp_path):
    _publish(client, tmp_path)
    tar_path = make_skill_tar(tmp_path / "again")
    token = _upload(client, tar_path).json()["staging_token"]
    resp = client.post("/api/skills/import", json={"staging_token": token})
    assert resp.status_code == 409


def test_import_with_expired_token_404s(client, catalog_root):
    resp = client.post("/api/skills/import", json={"staging_token": "0" * 32})
    assert resp.status_code == 404


def test_upload_rejects_non_tar(client, catalog_root, tmp_path):
    junk = tmp_path / "skill.zip"
    junk.write_bytes(b"PK\x03\x04not-a-tar")
    resp = _upload(client, junk, "skill.zip")
    assert resp.status_code == 400
    assert "tar" in resp.json()["detail"]


def test_upload_rejects_bad_frontmatter(client, catalog_root, tmp_path):
    src = make_skill_dir(tmp_path, with_script=False)
    (src / "SKILL.md").write_text("---\nname: Bad_Name!\ndescription: d\n---\n")
    import tarfile

    tar_path = tmp_path / "bad.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tar:
        tar.add(src, arcname="bad")
    resp = _upload(client, tar_path, "bad.tar.gz")
    assert resp.status_code == 400
    assert "invalid name" in resp.json()["detail"]


# --- listing / detail / versions -----------------------------------------

def test_list_filters_by_query_and_tag(client, catalog_root, tmp_path):
    _publish(client, tmp_path, name="pdf-forms")
    _publish(client, tmp_path, name="sql-tuning", description="Use when tuning slow queries.")

    assert len(client.get("/api/skills").json()) == 2
    assert [s["name"] for s in client.get("/api/skills?q=pdf").json()] == ["pdf-forms"]
    # Matches on description, not just name.
    assert [s["name"] for s in client.get("/api/skills?q=slow queries").json()] == ["sql-tuning"]

    client.patch("/api/skills/sql-tuning", json={"overlay": {"tags": ["database"]}})
    assert [s["name"] for s in client.get("/api/skills?tag=database").json()] == ["sql-tuning"]


def test_detail_versions_and_tree(client, catalog_root, tmp_path):
    _publish(client, tmp_path)

    detail = client.get("/api/skills/pdf-forms").json()
    assert detail["latest_version"] == "0.1.0"
    assert detail["frontmatter"]["name"] == "pdf-forms"

    versions = client.get("/api/skills/pdf-forms/versions").json()
    assert [v["version"] for v in versions] == ["0.1.0"]

    tree = client.get("/api/skills/pdf-forms/tree").json()
    assert "SKILL.md" in {f["path"] for f in tree}

    content = client.get("/api/skills/pdf-forms/file", params={"path": "scripts/fill.py"}).json()
    assert "filling" in content["content"]


def test_file_read_rejects_traversal(client, catalog_root, tmp_path):
    _publish(client, tmp_path)
    resp = client.get("/api/skills/pdf-forms/file", params={"path": "../../etc/passwd"})
    assert resp.status_code == 400


def test_unknown_skill_404s(client, catalog_root):
    assert client.get("/api/skills/nope").status_code == 404
    assert client.get("/api/skills/nope/versions").status_code == 404


# --- overlay --------------------------------------------------------------

def test_patch_overlay_updates_tags_and_rewrites_yaml(client, catalog_root, tmp_path):
    _publish(client, tmp_path)
    resp = client.patch(
        "/api/skills/pdf-forms", json={"overlay": {"tags": ["docs"], "display_name": "PDF Forms"}}
    )
    assert resp.status_code == 200
    assert resp.json()["tags"] == ["docs"]

    on_disk = sc.read_overlay("pdf-forms", "0.1.0")
    assert on_disk["tags"] == ["docs"]
    assert on_disk["display_name"] == "PDF Forms"


def test_patch_overlay_rejects_bad_enum(client, catalog_root, tmp_path):
    _publish(client, tmp_path)
    resp = client.patch("/api/skills/pdf-forms", json={"overlay": {"allowed_roles": ["root"]}})
    assert resp.status_code == 400


# --- delete ---------------------------------------------------------------

def test_delete_skill_removes_rows_and_files(client, catalog_root, tmp_path):
    _publish(client, tmp_path)
    assert client.delete("/api/skills/pdf-forms").status_code == 200
    assert client.get("/api/skills").json() == []
    assert sc.list_versions("pdf-forms") == []


def test_delete_skill_cleans_up_assistant_enablement(client, catalog_root, tmp_path, db_session):
    """Best-effort cleanup: a Platform Assistant allowlist grant for a
    deleted skill doesn't block the delete (unlike SkillAttachment above) and
    is removed so it doesn't silently point at nothing."""
    _publish(client, tmp_path)
    db_session.add(models.AssistantSkillEnablement(skill_name="pdf-forms"))
    db_session.commit()

    resp = client.delete("/api/skills/pdf-forms")
    assert resp.status_code == 200, resp.text

    assert db_session.query(models.AssistantSkillEnablement).filter(
        models.AssistantSkillEnablement.skill_name == "pdf-forms",
    ).first() is None


def test_delete_version_keeps_the_others(client, catalog_root, tmp_path, db_session):
    _publish(client, tmp_path)
    src = make_skill_dir(tmp_path / "v2", with_script=False)
    info = sc.scan_bundle(src)
    sc.write_catalog_entry("pdf-forms", "0.2.0", info.skill_root, overlay={}, provenance={})
    db_session.add(
        models.SkillEntry(
            name="pdf-forms", version="0.2.0", description="d", source_type="upload"
        )
    )
    db_session.commit()

    resp = client.delete("/api/skills/pdf-forms/0.2.0")
    assert resp.status_code == 200
    assert resp.json()["new_latest"] == "0.1.0"
    assert sc.list_versions("pdf-forms") == ["0.1.0"]


def test_delete_blocked_while_attached(client, catalog_root, tmp_path, db_session):
    _publish(client, tmp_path)
    inst = models.OwuiInstance(name="open-webui")
    db_session.add(inst)
    db_session.commit()
    db_session.add(models.SkillAttachment(instance_id=inst.id, skill_name="pdf-forms"))
    db_session.commit()

    resp = client.delete("/api/skills/pdf-forms")
    assert resp.status_code == 409
    assert "detach" in resp.json()["detail"]


def test_delete_version_blocked_when_pinned(client, catalog_root, tmp_path, db_session):
    _publish(client, tmp_path)
    inst = models.OwuiInstance(name="open-webui")
    db_session.add(inst)
    db_session.commit()
    db_session.add(
        models.SkillAttachment(
            instance_id=inst.id, skill_name="pdf-forms", pinned_version="0.1.0"
        )
    )
    db_session.commit()

    resp = client.delete("/api/skills/pdf-forms/0.1.0")
    assert resp.status_code == 409
    assert "pinned" in resp.json()["detail"]


# --- route ordering -------------------------------------------------------

@pytest.mark.parametrize(
    "path", ["/api/skills/marketplace/status", "/api/skills/bridge/status", "/api/skills/instances"]
)
def test_static_paths_are_not_swallowed_by_the_name_route(client, catalog_root, path):
    """A skill named 'marketplace' must not be able to shadow /marketplace/status."""
    resp = client.get(path)
    assert resp.status_code == 200, resp.text
    # A /{name} match would 404 with "no such skill" instead.
    assert "no such skill" not in resp.text


def test_agent_list_is_not_swallowed_by_the_name_route(client, catalog_root):
    resp = client.get("/api/skills/agent/list")
    # 401 (no service token) proves it reached the agent route, not /{name}.
    assert resp.status_code == 401


# --- bridge status degrades gracefully -----------------------------------

def test_bridge_status_ok_when_openwebui_absent(client, catalog_root):
    body = client.get("/api/skills/bridge/status").json()
    assert body == {"owui_installed": False, "instances": []}
