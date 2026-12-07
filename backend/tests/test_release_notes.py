import json
import subprocess
import sys
from pathlib import Path

from app.api import release_notes

REPO_ROOT = Path(__file__).resolve().parents[2]
BUMP_SCRIPT = REPO_ROOT / "scripts" / "bump_platform_version.py"


def test_get_release_notes_returns_bundled_file(client):
    resp = client.get("/api/release-notes")
    assert resp.status_code == 200
    data = resp.json()
    assert data["current_version"]
    assert isinstance(data["releases"], list)
    assert len(data["releases"]) >= 1
    # current_version mirrors the newest entry
    assert data["current_version"] == data["releases"][0]["version"]


def test_config_exposes_platform_version(client):
    data = client.get("/api/config").json()
    assert "platform_version" in data
    assert data["platform_version"] == release_notes.get_current_version()


def test_loader_handles_missing_file(monkeypatch, tmp_path):
    monkeypatch.setenv("WEAVERAI_RELEASE_NOTES_PATH", str(tmp_path / "nope.json"))
    out = release_notes.load_release_notes()
    assert out == {"current_version": "0.0.0", "releases": []}


def test_loader_reads_override_path(monkeypatch, tmp_path):
    f = tmp_path / "rn.json"
    f.write_text(json.dumps({"releases": [{"version": "9.9.9", "date": "2030-01-01",
                                           "title": "x", "highlights": [], "changes": []}]}))
    monkeypatch.setenv("WEAVERAI_RELEASE_NOTES_PATH", str(f))
    assert release_notes.get_current_version() == "9.9.9"


def test_deploy_tags_match_release_notes_when_semver():
    """values.yaml semver tags must match release-notes.json[0].version.

    Enforced by scripts/bump_platform_version.py.
    """
    assert BUMP_SCRIPT.is_file(), f"missing {BUMP_SCRIPT}"
    proc = subprocess.run(
        [sys.executable, str(BUMP_SCRIPT), "check"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
