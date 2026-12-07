"""Unit tests for the skills catalog service: parsing, validation, caps, path safety."""
from __future__ import annotations

import io
import tarfile

import pytest

from app.services import skill_catalog as sc
from tests.conftest_skills import make_skill_dir, make_skill_tar


# --- frontmatter ----------------------------------------------------------

def test_parse_and_validate_happy_path():
    fm, body = sc.parse_skill_md(
        "---\nname: pdf-forms\ndescription: Use when filling PDF forms.\nlicense: MIT\n---\n\n# Body\n"
    )
    out = sc.validate_frontmatter(fm)
    assert out["name"] == "pdf-forms"
    assert out["description"] == "Use when filling PDF forms."
    assert out["license"] == "MIT"
    assert body.strip() == "# Body"


def test_parse_tolerates_bom_and_crlf():
    fm, body = sc.parse_skill_md(
        "﻿---\r\nname: ok-name\r\ndescription: fine\r\n---\r\n\r\nbody\r\n"
    )
    assert sc.validate_frontmatter(fm)["name"] == "ok-name"
    assert body.strip() == "body"


@pytest.mark.parametrize(
    "text, message",
    [
        ("name: x\n", "must begin with"),
        ("---\nname: x\n", "never closed"),
        ("---\n- a\n- b\n---\nbody\n", "must be a mapping"),
    ],
)
def test_parse_rejects_malformed(text, message):
    with pytest.raises(ValueError, match=message):
        sc.parse_skill_md(text)


@pytest.mark.parametrize(
    "fm, message",
    [
        ({"description": "d"}, "'name' is required"),
        ({"name": "ok-name"}, "'description' is required"),
        ({"name": "ok-name", "description": "  "}, "'description' is required"),
        ({"name": "Bad_Name!", "description": "d"}, "invalid name"),
        ({"name": "ok-name", "description": "x" * 1100}, "exceeds 1024"),
        ({"name": "ok-name", "description": ["a"]}, "'description' is required"),
        ({"name": "ok-name", "description": "d", "allowed-tools": "Bash"}, "list of strings"),
    ],
)
def test_validate_frontmatter_rejects(fm, message):
    with pytest.raises(ValueError, match=message):
        sc.validate_frontmatter(fm)


def test_validate_frontmatter_drops_unknown_keys():
    out = sc.validate_frontmatter(
        {"name": "ok-name", "description": "d", "surprise": "value", "license": "MIT"}
    )
    assert "surprise" not in out
    assert out["license"] == "MIT"


# --- overlay --------------------------------------------------------------

def test_validate_overlay_defaults_when_absent():
    out = sc.validate_overlay(None)
    assert out["targets"] == ["open-webui"]
    assert out["tags"] == []


def test_validate_overlay_accepts_full_shape():
    out = sc.validate_overlay(
        {
            "targets": ["open-webui"],
            "tags": ["research", "internal"],
            "allowed_roles": ["admin"],
            "approval": {"state": "approved", "by": "bob"},
            "display_name": "PDF Forms",
            "nonsense": 1,
        }
    )
    assert out["tags"] == ["research", "internal"]
    assert out["approval"]["state"] == "approved"
    assert out["display_name"] == "PDF Forms"
    assert "nonsense" not in out


@pytest.mark.parametrize(
    "overlay, message",
    [
        ({"targets": ["slack"]}, "unknown values"),
        ({"allowed_roles": ["superuser"]}, "unknown values"),
        ({"approval": {"state": "maybe"}}, "approval.state"),
    ],
)
def test_validate_overlay_rejects(overlay, message):
    with pytest.raises(ValueError, match=message):
        sc.validate_overlay(overlay)


# --- caps and extraction safety ------------------------------------------

def _tar_with(members: dict[str, bytes], path):
    with tarfile.open(path, "w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return path


def test_extract_rejects_traversal(tmp_path):
    tar_path = _tar_with({"../evil.txt": b"x"}, tmp_path / "b.tar.gz")
    with pytest.raises(ValueError, match="escapes destination"):
        sc.extract_bundle(tar_path, tmp_path / "out")


def test_extract_rejects_absolute_paths(tmp_path):
    tar_path = _tar_with({"/etc/passwd": b"x"}, tmp_path / "b.tar.gz")
    with pytest.raises(ValueError, match="absolute paths"):
        sc.extract_bundle(tar_path, tmp_path / "out")


def test_extract_rejects_too_many_files(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "MAX_FILES", 3)
    tar_path = _tar_with({f"f{i}.txt": b"x" for i in range(5)}, tmp_path / "b.tar.gz")
    with pytest.raises(sc.SkillCapError, match="the limit is 3"):
        sc.extract_bundle(tar_path, tmp_path / "out")


def test_extract_rejects_bomb_before_writing_anything(tmp_path, monkeypatch):
    """The size check must happen before extraction, not after."""
    monkeypatch.setattr(sc, "MAX_UNCOMPRESSED_BYTES", 100)
    monkeypatch.setattr(sc, "MAX_FILE_BYTES", 10_000)
    tar_path = _tar_with({"big.txt": b"0" * 5000}, tmp_path / "b.tar.gz")
    out = tmp_path / "out"
    with pytest.raises(sc.SkillCapError, match="expands to"):
        sc.extract_bundle(tar_path, out)
    assert not any(out.iterdir())


def test_extract_rejects_oversized_single_file(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "MAX_FILE_BYTES", 100)
    tar_path = _tar_with({"big.txt": b"0" * 500}, tmp_path / "b.tar.gz")
    with pytest.raises(sc.SkillCapError, match="per-file limit"):
        sc.extract_bundle(tar_path, tmp_path / "out")


def test_scan_rejects_symlinks(tmp_path):
    src = make_skill_dir(tmp_path, with_script=False)
    (src / "link.md").symlink_to("/etc/passwd")
    with pytest.raises(ValueError, match="symlink"):
        sc.scan_bundle(src)


def test_scan_rejects_multiple_skill_md(tmp_path):
    root = tmp_path / "multi"
    make_skill_dir(root, name="one", with_script=False)
    make_skill_dir(root, name="two", with_script=False)
    with pytest.raises(ValueError, match="multiple SKILL.md"):
        sc.scan_bundle(root)


def test_scan_unwraps_single_toplevel_dir(tmp_path):
    """Git archives always wrap everything in one directory."""
    tar_path = make_skill_tar(tmp_path)
    out = sc.extract_bundle(tar_path, tmp_path / "out")
    info = sc.scan_bundle(out)
    assert info.name == "pdf-forms"
    assert info.skill_root.name == "pdf-forms"


def test_scan_warns_about_scripts(tmp_path):
    src = make_skill_dir(tmp_path, with_script=True)
    info = sc.scan_bundle(src)
    assert any("scripts/" in w for w in info.warnings)


def test_scan_has_no_script_warning_when_clean(tmp_path):
    src = make_skill_dir(tmp_path, with_script=False)
    assert not any("scripts/" in w for w in sc.scan_bundle(src).warnings)


# --- path safety on reads -------------------------------------------------

@pytest.mark.parametrize(
    "bad", ["../../etc/passwd", "/etc/passwd", "scripts/../../x", "", "   "]
)
def test_safe_join_rejects_traversal(tmp_path, bad):
    with pytest.raises(ValueError):
        sc._safe_join(tmp_path, bad)


def test_safe_join_allows_normal_paths(tmp_path):
    assert sc._safe_join(tmp_path, "scripts/fill.py") == tmp_path / "scripts" / "fill.py"


# --- store round trip -----------------------------------------------------

def test_write_read_delete_round_trip(tmp_path, catalog_root):
    src = make_skill_dir(tmp_path)
    info = sc.scan_bundle(src)

    sc.write_catalog_entry(
        "pdf-forms", "0.1.0", info.skill_root, overlay=info.overlay, provenance={"source_type": "upload"}
    )
    assert sc.list_versions("pdf-forms") == ["0.1.0"]

    tree = {f["path"] for f in sc.list_file_tree("pdf-forms")}
    assert "SKILL.md" in tree and "scripts/fill.py" in tree
    assert sc.PROVENANCE_FILE not in tree  # platform bookkeeping stays hidden
    assert sc.OVERLAY_FILE in tree

    md, truncated = sc.read_skill_md("pdf-forms")
    assert "pdf-forms" in md and not truncated
    assert "filling" in sc.read_skill_file("pdf-forms", "scripts/fill.py")["content"]

    sc.write_catalog_entry(
        "pdf-forms", "0.2.0", info.skill_root, overlay=info.overlay, provenance={}
    )
    assert sc.resolve_version("pdf-forms") == "0.2.0"

    sc.delete_version("pdf-forms", "0.2.0")
    assert sc.list_versions("pdf-forms") == ["0.1.0"]
    sc.delete_skill("pdf-forms")
    assert sc.list_versions("pdf-forms") == []


def test_write_refuses_duplicate_version(tmp_path, catalog_root):
    src = make_skill_dir(tmp_path)
    info = sc.scan_bundle(src)
    sc.write_catalog_entry("pdf-forms", "0.1.0", info.skill_root, overlay={}, provenance={})
    with pytest.raises(FileExistsError):
        sc.write_catalog_entry("pdf-forms", "0.1.0", info.skill_root, overlay={}, provenance={})


def test_read_file_marks_binary(tmp_path, catalog_root):
    src = make_skill_dir(tmp_path, with_script=False)
    (src / "assets").mkdir()
    (src / "assets" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    info = sc.scan_bundle(src)
    sc.write_catalog_entry("pdf-forms", "0.1.0", info.skill_root, overlay={}, provenance={})

    result = sc.read_skill_file("pdf-forms", "assets/logo.png")
    assert result["binary"] is True
    assert result["content"] == ""


def test_read_skill_md_truncates(tmp_path, catalog_root, monkeypatch):
    monkeypatch.setattr(sc, "READ_TRUNCATE_BYTES", 64)
    src = make_skill_dir(tmp_path, with_script=False)
    (src / "SKILL.md").write_text(
        "---\nname: pdf-forms\ndescription: d\n---\n\n" + ("x" * 500)
    )
    info = sc.scan_bundle(src)
    sc.write_catalog_entry("pdf-forms", "0.1.0", info.skill_root, overlay={}, provenance={})

    content, truncated = sc.read_skill_md("pdf-forms")
    assert truncated is True
    assert len(content) <= 64


def test_coerce_version_prefers_valid_semver():
    assert sc.coerce_version({"version": "1.2.3"}) == "1.2.3"
    assert sc.coerce_version({"version": "not-semver"}) == sc.DEFAULT_VERSION
    assert sc.coerce_version({"metadata": {"version": "2.0.0"}}) == "2.0.0"
    assert sc.coerce_version({}) == sc.DEFAULT_VERSION


def test_staging_token_must_be_hex(catalog_root):
    with pytest.raises(ValueError, match="invalid staging token"):
        sc.staging_dir("../../etc")


def test_gc_staging_removes_old_dirs(catalog_root, tmp_path):
    tar_path = make_skill_tar(tmp_path)
    token, _ = sc.stage_from_tar(tar_path)
    assert sc.staging_dir(token).is_dir()
    assert sc.gc_staging(max_age_seconds=-1) >= 1
    with pytest.raises(sc.SkillNotFound):
        sc.staging_dir(token)


# --- seeding + reindex (the air-gap path) --------------------------------

def test_sync_seed_skills_imports_from_shared(catalog_root, db_session, tmp_path):
    """Seeds shipped inside the apps catalog become installed skills at startup."""
    from app import models
    from app.catalog_paths import get_skills_seed_root

    make_skill_dir(get_skills_seed_root(), name="seeded", with_script=False)

    assert sc.sync_seed_skills(db_session) == 1
    row = db_session.query(models.SkillEntry).filter_by(name="seeded").one()
    assert row.source_type == "seed"
    assert row.published_by == "system"
    assert sc.list_versions("seeded") == ["0.1.0"]

    # Idempotent: a second startup must not duplicate it.
    assert sc.sync_seed_skills(db_session) == 0


def test_seed_never_shadows_an_uploaded_skill(catalog_root, db_session, tmp_path):
    from app import models
    from app.catalog_paths import get_skills_seed_root

    db_session.add(
        models.SkillEntry(
            name="seeded", version="9.0.0", description="mine", source_type="upload"
        )
    )
    db_session.commit()
    make_skill_dir(get_skills_seed_root(), name="seeded", with_script=False)

    assert sc.sync_seed_skills(db_session) == 0
    rows = db_session.query(models.SkillEntry).filter_by(name="seeded").all()
    assert [r.source_type for r in rows] == ["upload"]


def test_reindex_recovers_rows_for_on_disk_skills(catalog_root, db_session, tmp_path):
    """Self-healing after a PVC restore leaves files without their DB rows."""
    from app import models

    src = make_skill_dir(tmp_path, with_script=False)
    info = sc.scan_bundle(src)
    sc.write_catalog_entry(
        "pdf-forms", "0.1.0", info.skill_root, overlay=info.overlay, provenance={}
    )
    assert db_session.query(models.SkillEntry).count() == 0

    assert sc.reindex_from_disk(db_session) == 1
    row = db_session.query(models.SkillEntry).one()
    assert row.name == "pdf-forms"
    assert row.description == info.description

    assert sc.reindex_from_disk(db_session) == 0


def test_reindex_skips_unreadable_skills(catalog_root, db_session):
    """A hand-copied broken directory must not stop the whole startup pass."""
    from app import models

    broken = sc.version_dir("broken", "0.1.0")
    broken.mkdir(parents=True)
    (broken / "SKILL.md").write_text("no frontmatter\n")

    assert sc.reindex_from_disk(db_session) == 0
    assert db_session.query(models.SkillEntry).count() == 0
