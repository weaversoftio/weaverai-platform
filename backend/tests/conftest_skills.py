"""Shared helpers for the skills tests (imported, not auto-collected as fixtures)."""
from __future__ import annotations

import tarfile
from pathlib import Path

SKILL_MD = """---
name: {name}
description: {description}
---

# {name}

Do the thing. See references/notes.md.
"""


def make_skill_dir(
    root: Path,
    name: str = "pdf-forms",
    description: str = "Use when filling or extracting data from PDF forms.",
    *,
    with_script: bool = True,
) -> Path:
    """Build a valid unpacked skill directory under `root`."""
    src = root / name
    (src / "references").mkdir(parents=True, exist_ok=True)
    (src / "SKILL.md").write_text(SKILL_MD.format(name=name, description=description))
    (src / "references" / "notes.md").write_text("# notes\n\nSome reference material.\n")
    if with_script:
        (src / "scripts").mkdir(exist_ok=True)
        (src / "scripts" / "fill.py").write_text("print('filling')\n")
    return src


def make_skill_tar(root: Path, name: str = "pdf-forms", **kwargs) -> Path:
    """Build a .tar.gz of a valid skill, wrapped in a top-level dir like git archives."""
    src = make_skill_dir(root / "src", name=name, **kwargs)
    tar_path = root / f"{name}.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tar:
        tar.add(src, arcname=name)
    return tar_path
