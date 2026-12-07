"""Agent Skills catalog: SKILL.md parsing, bundle validation, filesystem store.

A skill is an Anthropic Agent Skill: a directory whose SKILL.md carries YAML
frontmatter (`name` + `description`) followed by markdown instructions, plus
optional scripts/, references/ and assets/ subdirectories. WeaverAI-only
metadata (tags, approval, targets) lives alongside it in weaverai.yaml so the
SKILL.md itself stays portable.

Content lives on the catalog filesystem (see catalog_paths.get_skills_catalog_root);
models.SkillEntry is only an index over it. Naming/semver rules are imported
from mcp_catalog so both catalogs agree.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import stat
import tarfile
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import yaml

from app.catalog_paths import get_skills_catalog_root, get_skills_seed_root
from app.services.archive_utils import safe_extract_tar
from app.services.mcp_catalog import (  # noqa: F401  (re-exported for callers)
    SEMVER_RE,
    highest_semver,
    validate_name,
    validate_semver,
)

logger = logging.getLogger(__name__)


# --- Caps -----------------------------------------------------------------
# Everything here is attacker-controlled input (an uploaded tarball or a public
# git repo), so every dimension that can be inflated gets a ceiling.
MAX_BUNDLE_BYTES = 10 * 1024 * 1024        # compressed upload
MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024  # sum of member sizes, checked BEFORE extracting
MAX_FILES = 500
# A whole marketplace source repo (e.g. github.com/anthropics/skills) holds many
# skills, not one — its combined file count routinely exceeds MAX_FILES even
# though any single skill inside it is small. Applied only to the whole-repo
# extraction in skill_marketplace.py; MAX_UNCOMPRESSED_BYTES/MAX_FILE_BYTES
# below still bound it, and the per-skill MAX_FILES cap is re-enforced by
# scan_bundle() once a specific skill directory is staged out of it.
MAX_REPO_INDEX_FILES = 20_000
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_SKILL_MD_BYTES = 256 * 1024
MAX_DESCRIPTION_CHARS = 1024
MAX_NAME_CHARS = 64
MAX_DEPTH = 8
READ_TRUNCATE_BYTES = 64 * 1024            # cap on what a single read returns to a model
STAGING_MAX_AGE_SECONDS = 3600

SKILL_MD = "SKILL.md"
OVERLAY_FILE = "weaverai.yaml"
PROVENANCE_FILE = ".weaverai-skill.json"
STAGING_DIRNAME = ".staging"

KNOWN_TARGETS = {"open-webui"}
KNOWN_ROLES = {"admin", "viewer"}
APPROVAL_STATES = {"approved", "pending", "rejected"}
EXPECTED_TOP_LEVEL_DIRS = {"scripts", "references", "assets"}

DEFAULT_VERSION = "0.1.0"

_TEXT_SUFFIXES = {
    ".md", ".txt", ".yaml", ".yml", ".json", ".py", ".sh", ".js", ".ts", ".toml",
    ".ini", ".cfg", ".csv", ".xml", ".html", ".sql", ".rst", ".env", "",
}


class SkillCapError(ValueError):
    """A bundle exceeded one of the size/count ceilings above."""


class SkillNotFound(LookupError):
    """No such skill (or skill version) in the store."""


@dataclass
class BundleInfo:
    """The result of validating an unpacked skill directory."""

    skill_root: Path
    frontmatter: dict[str, Any]
    body: str
    overlay: dict[str, Any]
    files: list[dict[str, Any]]
    file_count: int
    total_bytes: int
    warnings: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return str(self.frontmatter["name"])

    @property
    def description(self) -> str:
        return str(self.frontmatter["description"])


# --- SKILL.md parsing -----------------------------------------------------

def parse_skill_md(text: str) -> tuple[dict[str, Any], str]:
    """Split a SKILL.md into (frontmatter, markdown body).

    Tolerates a UTF-8 BOM and CRLF line endings; requires a leading `---` fence
    with a matching closing fence on its own line. Raises ValueError otherwise.
    """
    if text.startswith("﻿"):
        text = text[1:]
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    if not text.startswith("---\n"):
        raise ValueError(f"{SKILL_MD} must begin with a '---' YAML frontmatter fence")

    end = text.find("\n---", 3)
    while end != -1:
        after = text[end + 4:]
        if after == "" or after.startswith("\n"):
            break
        end = text.find("\n---", end + 1)
    if end == -1:
        raise ValueError(f"{SKILL_MD} frontmatter fence is never closed")

    raw = text[4:end + 1]
    body = text[end + 4:].lstrip("\n")

    try:
        loaded = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise ValueError(f"{SKILL_MD} frontmatter is not valid YAML: {exc}") from exc

    if loaded is None:
        loaded = {}
    if not isinstance(loaded, dict):
        raise ValueError(f"{SKILL_MD} frontmatter must be a mapping, got {type(loaded).__name__}")
    return loaded, body


def validate_frontmatter(fm: dict[str, Any]) -> dict[str, Any]:
    """Validate + normalise SKILL.md frontmatter. Unknown keys are dropped.

    `name` and `description` are the two fields an agent actually sees before
    loading a skill, so both are required and bounded.
    """
    name = fm.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("frontmatter 'name' is required and must be a string")
    name = name.strip()
    if len(name) > MAX_NAME_CHARS:
        raise ValueError(f"frontmatter 'name' exceeds {MAX_NAME_CHARS} characters")
    validate_name(name)

    description = fm.get("description")
    if not isinstance(description, str) or not description.strip():
        raise ValueError("frontmatter 'description' is required and must be a string")
    description = description.strip()
    if len(description) > MAX_DESCRIPTION_CHARS:
        raise ValueError(
            f"frontmatter 'description' exceeds {MAX_DESCRIPTION_CHARS} characters"
        )

    out: dict[str, Any] = {"name": name, "description": description}

    license_ = fm.get("license")
    if license_ is not None:
        if not isinstance(license_, str):
            raise ValueError("frontmatter 'license' must be a string")
        out["license"] = license_.strip()

    # Anthropic spells this `allowed-tools`; keep the on-disk spelling.
    allowed = fm.get("allowed-tools", fm.get("allowed_tools"))
    if allowed is not None:
        if not isinstance(allowed, list) or not all(isinstance(t, str) for t in allowed):
            raise ValueError("frontmatter 'allowed-tools' must be a list of strings")
        out["allowed-tools"] = allowed

    version = fm.get("version")
    if version is not None:
        if not isinstance(version, str):
            raise ValueError("frontmatter 'version' must be a string")
        out["version"] = version.strip()

    metadata = fm.get("metadata")
    if metadata is not None:
        if not isinstance(metadata, dict):
            raise ValueError("frontmatter 'metadata' must be a mapping")
        out["metadata"] = {str(k): v for k, v in metadata.items()}

    return out


def validate_overlay(d: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Validate the WeaverAI-only weaverai.yaml overlay. Unknown keys dropped."""
    if not d:
        return {"targets": ["open-webui"], "tags": [], "allowed_roles": []}
    if not isinstance(d, dict):
        raise ValueError(f"{OVERLAY_FILE} must be a mapping")

    out: dict[str, Any] = {}

    targets = d.get("targets") or ["open-webui"]
    if not isinstance(targets, list) or not all(isinstance(t, str) for t in targets):
        raise ValueError("overlay 'targets' must be a list of strings")
    unknown = set(targets) - KNOWN_TARGETS
    if unknown:
        raise ValueError(f"overlay 'targets' has unknown values: {sorted(unknown)}")
    out["targets"] = targets

    tags = d.get("tags") or []
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise ValueError("overlay 'tags' must be a list of strings")
    out["tags"] = [t.strip() for t in tags if t.strip()]

    roles = d.get("allowed_roles") or []
    if not isinstance(roles, list) or not all(isinstance(r, str) for r in roles):
        raise ValueError("overlay 'allowed_roles' must be a list of strings")
    unknown_roles = set(roles) - KNOWN_ROLES
    if unknown_roles:
        raise ValueError(f"overlay 'allowed_roles' has unknown values: {sorted(unknown_roles)}")
    out["allowed_roles"] = roles

    approval = d.get("approval")
    if approval is not None:
        if not isinstance(approval, dict):
            raise ValueError("overlay 'approval' must be a mapping")
        state = approval.get("state", "approved")
        if state not in APPROVAL_STATES:
            raise ValueError(f"overlay 'approval.state' must be one of {sorted(APPROVAL_STATES)}")
        out["approval"] = {
            "state": state,
            "by": approval.get("by"),
            "at": approval.get("at"),
            "note": approval.get("note"),
        }

    for key in ("display_name", "icon", "homepage"):
        val = d.get(key)
        if val is not None:
            if not isinstance(val, str):
                raise ValueError(f"overlay '{key}' must be a string")
            out[key] = val.strip()

    return out


# --- Path safety ----------------------------------------------------------

def _safe_join(base: Path, rel: str) -> Path:
    """Resolve `rel` under `base`, refusing traversal.

    The read-side twin of safe_extract_tar: that one guards writes during
    extraction, this one guards every read served back over the API.
    """
    if not rel or rel.strip() == "":
        raise ValueError("path is required")
    rel = rel.replace("\\", "/")
    # Checked before any stripping: an absolute path is a caller bug worth
    # surfacing, not something to silently reinterpret as relative.
    if rel.startswith("/") or os.path.isabs(rel):
        raise ValueError(f"invalid path {rel!r}: absolute paths are not allowed")
    if ".." in rel.split("/"):
        raise ValueError(f"invalid path {rel!r}: parent-directory references are not allowed")

    base_real = os.path.realpath(str(base))
    target = os.path.realpath(os.path.join(base_real, rel))
    if target != base_real and not target.startswith(base_real + os.sep):
        raise ValueError(f"invalid path {rel!r}: escapes the skill directory")
    return Path(target)


# --- Bundle extraction + scanning ----------------------------------------

def extract_bundle(tar_path: Path, dest: Path, *, max_files: Optional[int] = None) -> Path:
    """Extract a skill tarball into `dest`, enforcing caps before writing.

    safe_extract_tar covers tar-slip (absolute paths, traversal, links) but not
    resource exhaustion, so member count and total uncompressed size are checked
    here first — a decompression bomb must never reach the filesystem.

    `max_files` defaults to the per-skill MAX_FILES cap (resolved here, not as a
    bound default, so tests/callers can monkeypatch MAX_FILES); skill_marketplace.py
    passes MAX_REPO_INDEX_FILES when extracting a whole source repo instead of
    a single skill bundle (see that constant's docstring for why).
    """
    if max_files is None:
        max_files = MAX_FILES
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_path, "r:*") as tar:
        members = tar.getmembers()
        if len(members) > max_files:
            raise SkillCapError(f"bundle has {len(members)} entries; the limit is {max_files}")
        total = sum(m.size for m in members if m.isreg())
        if total > MAX_UNCOMPRESSED_BYTES:
            raise SkillCapError(
                f"bundle expands to {total} bytes; the limit is {MAX_UNCOMPRESSED_BYTES}"
            )
        oversized = next((m for m in members if m.isreg() and m.size > MAX_FILE_BYTES), None)
        if oversized is not None:
            raise SkillCapError(
                f"'{oversized.name}' is {oversized.size} bytes; the per-file limit is {MAX_FILE_BYTES}"
            )
        safe_extract_tar(tar, dest)
    return dest


def _find_skill_root(root: Path) -> Path:
    """Locate the directory holding SKILL.md.

    Handles the three shapes we actually receive: a bare skill dir, a tarball
    with a single wrapper dir (every git archive has one), and a repo subtree.
    """
    if (root / SKILL_MD).is_file():
        return root

    children = [p for p in root.iterdir() if not p.name.startswith(".")]
    dirs = [p for p in children if p.is_dir()]
    if len(dirs) == 1 and (dirs[0] / SKILL_MD).is_file():
        return dirs[0]

    candidates: list[Path] = []
    for depth in range(1, 4):
        pattern = "/".join(["*"] * depth) + f"/{SKILL_MD}"
        candidates = [p.parent for p in root.glob(pattern) if p.is_file()]
        if candidates:
            break
    if not candidates:
        raise ValueError(f"no {SKILL_MD} found in the bundle")
    if len(candidates) > 1:
        rels = sorted(str(c.relative_to(root)) for c in candidates)
        raise ValueError(
            f"bundle contains multiple {SKILL_MD} files ({', '.join(rels[:5])}); "
            "upload one skill at a time"
        )
    return candidates[0]


def scan_bundle(root: Path) -> BundleInfo:
    """Validate an unpacked skill directory and describe its contents."""
    skill_root = _find_skill_root(root)

    md_path = skill_root / SKILL_MD
    if md_path.stat().st_size > MAX_SKILL_MD_BYTES:
        raise SkillCapError(f"{SKILL_MD} exceeds {MAX_SKILL_MD_BYTES} bytes")
    frontmatter_raw, body = parse_skill_md(md_path.read_text(encoding="utf-8", errors="replace"))
    frontmatter = validate_frontmatter(frontmatter_raw)

    overlay_path = skill_root / OVERLAY_FILE
    overlay_raw = None
    if overlay_path.is_file():
        try:
            overlay_raw = yaml.safe_load(overlay_path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise ValueError(f"{OVERLAY_FILE} is not valid YAML: {exc}") from exc
    overlay = validate_overlay(overlay_raw)

    files: list[dict[str, Any]] = []
    total_bytes = 0
    warnings: list[str] = []
    executable_scripts: list[str] = []

    for path in sorted(skill_root.rglob("*")):
        rel = path.relative_to(skill_root)
        rel_str = rel.as_posix()
        if len(rel.parts) > MAX_DEPTH:
            raise SkillCapError(f"'{rel_str}' is nested deeper than {MAX_DEPTH} levels")
        if path.is_symlink():
            raise ValueError(f"'{rel_str}' is a symlink; symlinks are not allowed in a skill bundle")
        if path.is_dir():
            files.append({"path": rel_str, "size": 0, "is_dir": True})
            continue
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise SkillCapError(f"'{rel_str}' is {size} bytes; the per-file limit is {MAX_FILE_BYTES}")
        total_bytes += size
        if total_bytes > MAX_UNCOMPRESSED_BYTES:
            raise SkillCapError(f"skill exceeds {MAX_UNCOMPRESSED_BYTES} bytes in total")
        files.append({"path": rel_str, "size": size, "is_dir": False})
        if path.stat().st_mode & stat.S_IXUSR and rel.parts[0] == "scripts":
            executable_scripts.append(rel_str)

    file_count = sum(1 for f in files if not f["is_dir"])
    if file_count > MAX_FILES:
        raise SkillCapError(f"skill has {file_count} files; the limit is {MAX_FILES}")

    # Non-fatal signals, surfaced in the pre-import review UI. Scripts are the
    # important one: importing a skill means an agent may later execute them.
    script_files = [f["path"] for f in files if not f["is_dir"] and f["path"].startswith("scripts/")]
    if script_files:
        warnings.append(
            f"contains {len(script_files)} file(s) under scripts/ that an agent may execute"
        )
    if executable_scripts:
        warnings.append(f"executable scripts: {', '.join(sorted(executable_scripts)[:5])}")
    unexpected = sorted(
        {
            f["path"].split("/")[0]
            for f in files
            if f["is_dir"] and "/" not in f["path"] and f["path"] not in EXPECTED_TOP_LEVEL_DIRS
        }
    )
    if unexpected:
        warnings.append(f"unexpected top-level director{'y' if len(unexpected) == 1 else 'ies'}: {', '.join(unexpected)}")
    if frontmatter.get("allowed-tools"):
        warnings.append(f"requests tools: {', '.join(frontmatter['allowed-tools'][:8])}")

    return BundleInfo(
        skill_root=skill_root,
        frontmatter=frontmatter,
        body=body,
        overlay=overlay,
        files=files,
        file_count=file_count,
        total_bytes=total_bytes,
        warnings=warnings,
    )


def coerce_version(frontmatter: dict[str, Any]) -> str:
    """Pick a semver for a bundle: frontmatter version, metadata version, else 0.1.0."""
    candidate = frontmatter.get("version")
    if isinstance(candidate, str) and SEMVER_RE.match(candidate.strip()):
        return candidate.strip()
    meta = frontmatter.get("metadata") or {}
    candidate = meta.get("version") if isinstance(meta, dict) else None
    if isinstance(candidate, str) and SEMVER_RE.match(candidate.strip()):
        return candidate.strip()
    return DEFAULT_VERSION


# --- Store layout ---------------------------------------------------------

def skill_dir(name: str) -> Path:
    return get_skills_catalog_root() / name


def version_dir(name: str, version: str) -> Path:
    return get_skills_catalog_root() / name / version


def staging_root() -> Path:
    root = get_skills_catalog_root() / STAGING_DIRNAME
    root.mkdir(parents=True, exist_ok=True)
    return root


def new_staging_dir() -> tuple[str, Path]:
    token = uuid.uuid4().hex
    path = staging_root() / token
    path.mkdir(parents=True, exist_ok=False)
    return token, path


def staging_dir(token: str) -> Path:
    """Resolve a staging token, refusing anything that isn't a plain hex token."""
    if not token or not all(c in "0123456789abcdef" for c in token) or len(token) != 32:
        raise ValueError("invalid staging token")
    path = staging_root() / token
    if not path.is_dir():
        raise SkillNotFound("staging area expired; preview the skill again")
    return path


def gc_staging(max_age_seconds: int = STAGING_MAX_AGE_SECONDS) -> int:
    """Drop staging dirs older than max_age_seconds. Returns how many were removed."""
    root = staging_root()
    cutoff = time.time() - max_age_seconds
    removed = 0
    for path in root.iterdir():
        try:
            if path.is_dir() and path.stat().st_mtime < cutoff:
                shutil.rmtree(path, ignore_errors=True)
                removed += 1
        except OSError:  # pragma: no cover - transient FS races during GC
            logger.debug("skill staging GC skipped %s", path, exc_info=True)
    return removed


# --- Store reads/writes ---------------------------------------------------

def write_catalog_entry(
    name: str,
    version: str,
    src_dir: Path,
    *,
    overlay: dict[str, Any],
    provenance: dict[str, Any],
) -> Path:
    """Publish a validated skill directory into the store.

    Copies to a temp sibling then os.replace()s it into place, so a reader never
    observes a half-written version directory. Refuses an existing version —
    callers map that to 409.
    """
    validate_name(name)
    validate_semver(version)

    final = version_dir(name, version)
    if final.exists():
        raise FileExistsError(f"skill {name} version {version} already exists")

    final.parent.mkdir(parents=True, exist_ok=True)
    tmp = final.parent / f"{version}.tmp-{uuid.uuid4().hex[:8]}"
    if tmp.exists():  # pragma: no cover - uuid collision
        shutil.rmtree(tmp)
    shutil.copytree(src_dir, tmp)

    (tmp / OVERLAY_FILE).write_text(
        yaml.safe_dump(overlay, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    (tmp / PROVENANCE_FILE).write_text(
        json.dumps(provenance, indent=2, sort_keys=True, default=str), encoding="utf-8"
    )

    try:
        os.replace(tmp, final)
    except OSError:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return final


def list_versions(name: str) -> list[str]:
    """Semver-sorted versions of a skill present on disk (newest last)."""
    base = skill_dir(name)
    if not base.is_dir():
        return []
    out = []
    for p in base.iterdir():
        if p.is_dir() and SEMVER_RE.match(p.name):
            out.append(p.name)
    return sorted(out, key=lambda v: tuple(int(x) for x in v.split(".")))


def resolve_version(name: str, version: Optional[str] = None) -> str:
    """Return `version` if it exists on disk, else the highest available."""
    versions = list_versions(name)
    if not versions:
        raise SkillNotFound(f"no such skill: {name}")
    if version:
        if version not in versions:
            raise SkillNotFound(f"skill {name} has no version {version}")
        return version
    return highest_semver(versions)


def read_skill_md(name: str, version: Optional[str] = None) -> tuple[str, bool]:
    """Return (SKILL.md text, truncated). Truncated at READ_TRUNCATE_BYTES."""
    resolved = resolve_version(name, version)
    path = version_dir(name, resolved) / SKILL_MD
    if not path.is_file():
        raise SkillNotFound(f"{name}@{resolved} has no {SKILL_MD}")
    data = path.read_bytes()
    if len(data) > READ_TRUNCATE_BYTES:
        return data[:READ_TRUNCATE_BYTES].decode("utf-8", errors="replace"), True
    return data.decode("utf-8", errors="replace"), False


def _looks_binary(path: Path, data: bytes) -> bool:
    if path.suffix.lower() in _TEXT_SUFFIXES:
        return b"\x00" in data
    return b"\x00" in data or not _is_mostly_text(data)


def _is_mostly_text(data: bytes) -> bool:
    if not data:
        return True
    sample = data[:4096]
    printable = sum(1 for b in sample if b in (9, 10, 13) or 32 <= b < 127)
    return printable / len(sample) > 0.85


def read_skill_file(
    name: str, rel_path: str, version: Optional[str] = None
) -> dict[str, Any]:
    """Read one bundled file. Returns {path, version, content, size, truncated, binary}."""
    resolved = resolve_version(name, version)
    base = version_dir(name, resolved)
    target = _safe_join(base, rel_path)
    if not target.is_file():
        raise SkillNotFound(f"{name}@{resolved} has no file {rel_path}")

    size = target.stat().st_size
    data = target.read_bytes()[:READ_TRUNCATE_BYTES]
    if _looks_binary(target, data):
        return {
            "path": rel_path,
            "version": resolved,
            "content": "",
            "size": size,
            "truncated": False,
            "binary": True,
        }
    return {
        "path": rel_path,
        "version": resolved,
        "content": data.decode("utf-8", errors="replace"),
        "size": size,
        "truncated": size > READ_TRUNCATE_BYTES,
        "binary": False,
    }


def list_file_tree(name: str, version: Optional[str] = None) -> list[dict[str, Any]]:
    """Flat listing of a skill version's files, excluding platform bookkeeping."""
    resolved = resolve_version(name, version)
    base = version_dir(name, resolved)
    out: list[dict[str, Any]] = []
    for path in sorted(base.rglob("*")):
        rel = path.relative_to(base).as_posix()
        if rel == PROVENANCE_FILE:
            continue
        out.append(
            {"path": rel, "size": 0 if path.is_dir() else path.stat().st_size, "is_dir": path.is_dir()}
        )
    return out


def read_provenance(name: str, version: str) -> dict[str, Any]:
    path = version_dir(name, version) / PROVENANCE_FILE
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, json.JSONDecodeError):
        logger.warning("unreadable provenance for %s@%s", name, version, exc_info=True)
        return {}


def read_overlay(name: str, version: str) -> dict[str, Any]:
    path = version_dir(name, version) / OVERLAY_FILE
    if not path.is_file():
        return validate_overlay(None)
    try:
        return validate_overlay(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    except (OSError, ValueError, yaml.YAMLError):
        logger.warning("unreadable overlay for %s@%s", name, version, exc_info=True)
        return validate_overlay(None)


def write_overlay(name: str, version: str, overlay: dict[str, Any]) -> None:
    base = version_dir(name, version)
    if not base.is_dir():
        raise SkillNotFound(f"no such skill version: {name}@{version}")
    (base / OVERLAY_FILE).write_text(
        yaml.safe_dump(overlay, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )


def delete_version(name: str, version: str) -> None:
    path = version_dir(name, version)
    if path.exists():
        shutil.rmtree(path)
    parent = skill_dir(name)
    if parent.is_dir() and not any(parent.iterdir()):
        parent.rmdir()


def delete_skill(name: str) -> None:
    path = skill_dir(name)
    if path.exists():
        shutil.rmtree(path)


def bundle_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def dir_sha256(root: Path) -> str:
    """Content hash of a directory tree — stable across copies, unlike a tarball."""
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


# --- DB index maintenance -------------------------------------------------

def _entry_kwargs_from_disk(name: str, version: str) -> dict[str, Any]:
    base = version_dir(name, version)
    frontmatter_raw, _ = parse_skill_md((base / SKILL_MD).read_text(encoding="utf-8", errors="replace"))
    frontmatter = validate_frontmatter(frontmatter_raw)
    overlay = read_overlay(name, version)
    provenance = read_provenance(name, version)
    files = [f for f in list_file_tree(name, version) if not f["is_dir"]]
    return {
        "name": name,
        "version": version,
        "description": frontmatter["description"],
        "frontmatter_json": frontmatter,
        "overlay_json": overlay,
        "tags": overlay.get("tags", []),
        "source_type": provenance.get("source_type", "upload"),
        "source_repo_url": provenance.get("source_repo_url"),
        "source_ref": provenance.get("source_ref"),
        "source_path": provenance.get("source_path"),
        "bundle_sha256": provenance.get("bundle_sha256"),
        "file_count": len(files),
        "total_bytes": sum(int(f["size"]) for f in files),
        "published_by": provenance.get("published_by"),
        "status": "ready",
    }


def reindex_from_disk(db: Any) -> int:
    """Create SkillEntry rows for on-disk skills the DB doesn't know about.

    Makes the store self-healing: a restored PVC, a hand-copied skill, or the
    seed set delivered by AppsBundle all become visible without a re-import.
    Returns the number of rows created.
    """
    from app import models

    root = get_skills_catalog_root()
    created = 0
    for skill_path in sorted(root.iterdir()):
        if not skill_path.is_dir() or skill_path.name.startswith("."):
            continue
        name = skill_path.name
        for version in list_versions(name):
            exists = (
                db.query(models.SkillEntry)
                .filter(models.SkillEntry.name == name, models.SkillEntry.version == version)
                .first()
            )
            if exists:
                continue
            try:
                kwargs = _entry_kwargs_from_disk(name, version)
            except (OSError, ValueError) as exc:
                logger.warning("skipping unreadable skill %s@%s: %s", name, version, exc)
                continue
            db.add(models.SkillEntry(**kwargs))
            created += 1
    if created:
        db.commit()
        logger.info("skills: indexed %d skill version(s) from disk", created)
    return created


def sync_seed_skills(db: Any) -> int:
    """Copy skills shipped under _shared/skills into the writable store.

    Seeds are what make the feature usable in an air-gapped install. An admin's
    own upload of the same name always wins: seeds never overwrite.
    """
    from app import models

    seed_root = get_skills_seed_root()
    imported = 0
    for seed_path in sorted(seed_root.iterdir()):
        if not seed_path.is_dir() or seed_path.name.startswith("."):
            continue
        try:
            info = scan_bundle(seed_path)
        except (OSError, ValueError) as exc:
            logger.warning("skipping malformed seed skill %s: %s", seed_path.name, exc)
            continue

        name = info.name
        version = coerce_version(info.frontmatter)
        if version_dir(name, version).exists():
            continue

        existing = db.query(models.SkillEntry).filter(models.SkillEntry.name == name).first()
        if existing is not None and existing.source_type != "seed":
            logger.info("seed skill %r shadowed by an existing %s skill; skipping", name, existing.source_type)
            continue

        provenance = {
            "source_type": "seed",
            "source_path": seed_path.name,
            "published_by": "system",
            "published_at": datetime.now(timezone.utc).isoformat(),
            "bundle_sha256": dir_sha256(info.skill_root),
        }
        try:
            write_catalog_entry(
                name, version, info.skill_root, overlay=info.overlay, provenance=provenance
            )
        except (FileExistsError, OSError, ValueError) as exc:
            logger.warning("could not seed skill %s@%s: %s", name, version, exc)
            continue

        db.add(models.SkillEntry(**_entry_kwargs_from_disk(name, version)))
        imported += 1

    if imported:
        db.commit()
        logger.info("skills: seeded %d skill(s) from the apps catalog", imported)
    return imported


def stage_from_tar(tar_path: Path) -> tuple[str, BundleInfo]:
    """Unpack + validate an uploaded tarball into a staging dir for review."""
    gc_staging()
    token, dest = new_staging_dir()
    try:
        extract_bundle(tar_path, dest)
        return token, scan_bundle(dest)
    except Exception:
        shutil.rmtree(dest, ignore_errors=True)
        raise


def stage_from_directory(src: Path) -> tuple[str, BundleInfo]:
    """Copy an already-unpacked skill dir into staging (used by the marketplace)."""
    gc_staging()
    token, dest = new_staging_dir()
    try:
        shutil.copytree(src, dest, dirs_exist_ok=True)
        return token, scan_bundle(dest)
    except Exception:
        shutil.rmtree(dest, ignore_errors=True)
        raise


def build_preview(token: str, info: BundleInfo, source: dict[str, Any]) -> dict[str, Any]:
    """The payload the pre-import review UI renders before an admin confirms."""
    body_bytes = info.body.encode("utf-8")
    truncated = len(body_bytes) > READ_TRUNCATE_BYTES
    skill_md = (
        body_bytes[:READ_TRUNCATE_BYTES].decode("utf-8", errors="replace") if truncated else info.body
    )
    return {
        "staging_token": token,
        "name": info.name,
        "version": coerce_version(info.frontmatter),
        "description": info.description,
        "frontmatter": info.frontmatter,
        "overlay": info.overlay,
        "file_tree": info.files,
        "skill_md": skill_md,
        "skill_md_truncated": truncated,
        "file_count": info.file_count,
        "total_bytes": info.total_bytes,
        "warnings": info.warnings,
        "source": source,
    }


def import_staged(
    db: Any,
    token: str,
    *,
    name: Optional[str] = None,
    version: Optional[str] = None,
    overlay: Optional[dict[str, Any]] = None,
    publisher: Optional[str] = None,
    source: Optional[dict[str, Any]] = None,
) -> Any:
    """Publish a staged bundle. Re-validates from disk — the preview is not trusted."""
    from app import models

    staged = staging_dir(token)
    info = scan_bundle(staged)

    final_name = (name or info.name).strip()
    validate_name(final_name)
    final_version = (version or coerce_version(info.frontmatter)).strip()
    validate_semver(final_version)

    final_overlay = validate_overlay({**info.overlay, **(overlay or {})})
    src = source or {}
    provenance = {
        "source_type": src.get("source_type", "upload"),
        "source_repo_url": src.get("source_repo_url"),
        "source_ref": src.get("source_ref"),
        "source_path": src.get("source_path"),
        "published_by": publisher,
        "published_at": datetime.now(timezone.utc).isoformat(),
        "bundle_sha256": dir_sha256(info.skill_root),
    }

    write_catalog_entry(
        final_name, final_version, info.skill_root, overlay=final_overlay, provenance=provenance
    )

    entry = models.SkillEntry(**_entry_kwargs_from_disk(final_name, final_version))
    db.add(entry)
    try:
        db.commit()
    except Exception:
        db.rollback()
        delete_version(final_name, final_version)
        raise
    db.refresh(entry)

    shutil.rmtree(staged, ignore_errors=True)
    return entry


def make_tempdir(prefix: str = "weaverai-skill-") -> tempfile.TemporaryDirectory:
    """TemporaryDirectory factory so callers don't each import tempfile."""
    return tempfile.TemporaryDirectory(prefix=prefix)
