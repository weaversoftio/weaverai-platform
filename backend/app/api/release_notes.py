"""
Release notes endpoint.

Serves the platform changelog from a static JSON file baked into the backend
image (so it's always available regardless of the catalog PVC state). The top
entry's version is the canonical platform version, surfaced via /api/config.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from fastapi import APIRouter

from app import schemas

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/release-notes", tags=["release-notes"])


def _release_notes_path() -> Path:
    """Resolve the release-notes file. Env override wins, else bundled default."""
    env = os.environ.get("WEAVERAI_RELEASE_NOTES_PATH", "").strip()
    if env:
        return Path(env)
    return Path(__file__).resolve().parent.parent / "data" / "release-notes.json"


def load_release_notes() -> dict:
    """Read + parse the release-notes file. Returns empty payload on any failure."""
    path = _release_notes_path()
    try:
        data = json.loads(path.read_text())
        releases = data.get("releases", []) or []
        current = releases[0]["version"] if releases else "0.0.0"
        return {"current_version": current, "releases": releases}
    except FileNotFoundError:
        logger.warning("Release notes file not found at %s", path)
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        logger.warning("Failed to parse release notes at %s: %s", path, exc)
    return {"current_version": "0.0.0", "releases": []}


def get_current_version() -> str:
    """Canonical platform version = newest release entry's version."""
    return load_release_notes()["current_version"]


@router.get("", response_model=schemas.ReleaseNotesResponse)
def get_release_notes():
    return load_release_notes()
