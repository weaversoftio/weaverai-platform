#!/usr/bin/env python3
"""Keep platform image tags and release-notes.json in lockstep.

Commands:
  bump <version>   Set both image tags + prepend a release-notes entry
                   (changelog text auto-built from git commits since the
                   previous top entry).
  sync             If values.yaml tags and releases[0].version disagree,
                   edit the files so they match (preferring a semver tag
                   bump in values.yaml as the new current version).
  check            Exit 0 if in sync, 1 if not (for tests / CI).

Only immutable semver tags (X.Y.Z) drive release-notes edits. Ad-hoc demo
tags like ``abc1234-demo`` are ignored by sync/check so they don't trash
the changelog.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RELEASE_NOTES = REPO_ROOT / "backend" / "app" / "data" / "release-notes.json"
VALUES = REPO_ROOT / "backend" / "deploy" / "values.yaml"

SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
TAG_LINE_RE = re.compile(
    r'^(\s*tag:\s*")([^"]+)("\s*)$',
    re.MULTILINE,
)

# Commits we never put in the user-facing What's New list.
SKIP_SUBJECT_RE = re.compile(
    r"^(Merge |Merged in |fix changelog hook|Add commit-msg hook|"
    r"chore:|docs:|wip\b)",
    re.IGNORECASE,
)


def _run_git(*args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or "git failed")
    return proc.stdout


def parse_semver(value: str) -> tuple[int, int, int] | None:
    m = SEMVER_RE.match(value.strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def semver_ge(a: str, b: str) -> bool:
    pa, pb = parse_semver(a), parse_semver(b)
    if pa is None or pb is None:
        return False
    return pa >= pb


def load_release_notes() -> dict:
    return json.loads(RELEASE_NOTES.read_text(encoding="utf-8"))


def save_release_notes(data: dict) -> None:
    RELEASE_NOTES.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def read_values_tags() -> tuple[str, str]:
    """Return (backend_tag, frontend_tag) from values.yaml."""
    text = VALUES.read_text(encoding="utf-8")
    # Match the two image.tag lines under backend / frontend blocks in order.
    tags = TAG_LINE_RE.findall(text)
    if len(tags) < 2:
        raise RuntimeError(f"expected >=2 tag: lines in {VALUES}, found {len(tags)}")
    # First tag under backend.image, second under frontend.image (file order today).
    return tags[0][1], tags[1][1]


def write_values_tags(version: str) -> None:
    text = VALUES.read_text(encoding="utf-8")
    matches = list(TAG_LINE_RE.finditer(text))
    if len(matches) < 2:
        raise RuntimeError(f"expected >=2 tag: lines in {VALUES}")
    # Replace only the first two (backend + frontend image tags).
    out = text
    # Replace from the end so offsets stay valid.
    for match in reversed(matches[:2]):
        out = out[: match.start(2)] + version + out[match.end(2) :]
    VALUES.write_text(out, encoding="utf-8")


def canonical_values_version() -> str | None:
    """Newest semver among backend/frontend tags, or None if neither is semver."""
    backend, frontend = read_values_tags()
    candidates = [t for t in (backend, frontend) if parse_semver(t)]
    if not candidates:
        return None
    return max(candidates, key=lambda t: parse_semver(t) or (0, 0, 0))


def current_notes_version(data: dict | None = None) -> str:
    data = data or load_release_notes()
    releases = data.get("releases") or []
    if not releases:
        return "0.0.0"
    return str(releases[0].get("version") or "0.0.0")


def classify_subject(subject: str) -> str:
    s = subject.strip()
    low = s.lower()
    if low.startswith(("fix", "bugfix")) or re.match(r"^fix\b", low):
        return "fixed"
    if low.startswith(("add", "feat", "feature", "introduce", "support")):
        return "added"
    if low.startswith(("remove", "drop", "delete", "deprecate")):
        return "removed"
    if low.startswith(("change", "update", "improve", "refactor", "rename", "make ")):
        return "changed"
    return "changed"


def collect_commits_since(previous_version: str) -> list[str]:
    """Subjects since the commit that last touched release-notes at previous_version.

    Falls back to ``git log -30`` if history for that version can't be found.
    """
    subjects: list[str] = []
    # Prefer: commits after the release-notes.json change that introduced previous_version.
    try:
        blame = _run_git(
            "log",
            "-1",
            "--format=%H",
            "-S",
            f'"version": "{previous_version}"',
            "--",
            str(RELEASE_NOTES.relative_to(REPO_ROOT)).replace("\\", "/"),
        ).strip()
    except RuntimeError:
        blame = ""

    if blame:
        log = _run_git("log", "--format=%s", f"{blame}..HEAD")
    else:
        log = _run_git("log", "--format=%s", "-40")

    for line in log.splitlines():
        subject = line.strip()
        if not subject or SKIP_SUBJECT_RE.match(subject):
            continue
        subjects.append(subject)
    return subjects


def build_release_entry(
    version: str,
    *,
    title: str | None,
    release_date: str | None,
    previous_version: str,
) -> dict:
    subjects = collect_commits_since(previous_version)
    changes = []
    seen: set[str] = set()
    for subject in subjects:
        key = subject.casefold()
        if key in seen:
            continue
        seen.add(key)
        changes.append({"type": classify_subject(subject), "text": subject.rstrip(".")})
        if len(changes) >= 12:
            break

    if not changes:
        changes = [
            {
                "type": "changed",
                "text": f"Platform release {version}",
            }
        ]

    if not title:
        # Prefer first "added"-ish subject, else first subject, else version.
        added = next((c["text"] for c in changes if c["type"] == "added"), None)
        title = (added or changes[0]["text"])[:80]

    highlights = [c["text"] for c in changes[:2]]

    return {
        "version": version,
        "date": release_date or date.today().isoformat(),
        "title": title,
        "highlights": highlights,
        "changes": changes,
    }


def prepend_release(entry: dict, data: dict | None = None) -> dict:
    data = data or load_release_notes()
    releases = list(data.get("releases") or [])
    if releases and releases[0].get("version") == entry["version"]:
        # Replace the top entry in place (re-sync content) rather than duplicate.
        releases[0] = entry
    else:
        releases.insert(0, entry)
    data["releases"] = releases
    return data


def bump(version: str, *, title: str | None, release_date: str | None) -> None:
    if not parse_semver(version):
        raise SystemExit(f"version must be semver X.Y.Z, got {version!r}")
    data = load_release_notes()
    previous = current_notes_version(data)
    if previous == version:
        print(f"already at {version}; refreshing top entry + tags")
    elif parse_semver(previous) and not semver_ge(version, previous):
        raise SystemExit(f"refusing to bump backwards: {previous} -> {version}")

    entry = build_release_entry(
        version, title=title, release_date=release_date, previous_version=previous
    )
    data = prepend_release(entry, data)
    save_release_notes(data)
    write_values_tags(version)
    print(f"bumped to {version}")
    print(f"  release-notes: {RELEASE_NOTES.relative_to(REPO_ROOT)}")
    print(f"  values tags:   {VALUES.relative_to(REPO_ROOT)}")
    print(f"  changes:       {len(entry['changes'])} auto-filled from git")


def sync(*, if_needed: bool = False) -> int:
    """Align values.yaml tags and release-notes top entry.

    Returns 0 if already aligned or after a successful edit; 1 on error.
    """
    data = load_release_notes()
    notes_ver = current_notes_version(data)
    values_ver = canonical_values_version()

    backend, frontend = read_values_tags()

    # Demo / sha tags: don't invent release notes. Still OK if notes are semver.
    if values_ver is None:
        if if_needed:
            print(
                f"sync skipped: values tags are not semver "
                f"(backend={backend!r}, frontend={frontend!r})"
            )
            return 0
        print(
            f"values tags are not semver (backend={backend!r}, frontend={frontend!r}); "
            f"release notes stay at {notes_ver}",
            file=sys.stderr,
        )
        return 0

    if backend == frontend == notes_ver == values_ver:
        if not if_needed:
            print(f"in sync at {notes_ver}")
        return 0

    # Prefer the newer semver between notes and values as the target.
    target = values_ver
    if parse_semver(notes_ver) and semver_ge(notes_ver, values_ver):
        target = notes_ver

    changed = False
    if notes_ver != target:
        entry = build_release_entry(
            target, title=None, release_date=None, previous_version=notes_ver
        )
        data = prepend_release(entry, data)
        save_release_notes(data)
        changed = True
        print(f"updated release-notes.json top entry -> {target}")

    if backend != target or frontend != target:
        write_values_tags(target)
        changed = True
        print(f"updated values.yaml image tags -> {target}")

    if not changed and not if_needed:
        print(f"in sync at {target}")
    return 0


def check() -> int:
    data = load_release_notes()
    notes_ver = current_notes_version(data)
    backend, frontend = read_values_tags()
    values_ver = canonical_values_version()

    errors: list[str] = []
    if values_ver is None:
        # Non-semver deploy tags are allowed on a running demo; notes must still
        # be a valid semver (always true for our file).
        print(
            f"ok (notes={notes_ver}; values using non-semver "
            f"backend={backend!r} frontend={frontend!r})"
        )
        return 0

    if backend != frontend:
        errors.append(f"backend/frontend tags differ: {backend!r} vs {frontend!r}")
    if notes_ver != values_ver:
        errors.append(
            f"release-notes top {notes_ver!r} != values tag {values_ver!r}"
        )
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        print(
            "Run: python scripts/bump_platform_version.py sync",
            file=sys.stderr,
        )
        return 1
    print(f"ok ({notes_ver})")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    bump_p = sub.add_parser("bump", help="Bump to a new semver and edit release notes")
    bump_p.add_argument("version", help="New version, e.g. 1.9.1")
    bump_p.add_argument("--title", default=None, help="Release title override")
    bump_p.add_argument("--date", default=None, help="ISO date override (YYYY-MM-DD)")

    sync_p = sub.add_parser("sync", help="Auto-align tags and release notes")
    sync_p.add_argument(
        "--if-needed",
        action="store_true",
        help="Quiet no-op when already aligned or tags are non-semver (for git hooks)",
    )

    sub.add_parser("check", help="Exit 1 if tags and release notes disagree")

    args = parser.parse_args()
    if args.cmd == "bump":
        bump(args.version, title=args.title, release_date=args.date)
        return 0
    if args.cmd == "sync":
        return sync(if_needed=args.if_needed)
    if args.cmd == "check":
        return check()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
