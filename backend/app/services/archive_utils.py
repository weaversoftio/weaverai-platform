"""
Shared helpers for safely extracting tar archives from untrusted sources
(AppsBundle uploads, uploaded Helm chart tarballs).
"""
from __future__ import annotations

import os
import tarfile
from pathlib import Path
from typing import Union


def safe_extract_tar(tar: tarfile.TarFile, dest: Union[Path, str]) -> None:
    """Extract every member of `tar` into `dest`, refusing anything that would
    write outside `dest` (tar-slip): absolute paths, `../` traversal, and
    symlinks/hardlinks (whose target could point outside `dest`).
    """
    dest_real = os.path.realpath(str(dest))
    for member in tar.getmembers():
        if os.path.isabs(member.name):
            raise ValueError(f"Refusing to extract '{member.name}': absolute paths are not allowed")
        if member.issym() or member.islnk():
            raise ValueError(f"Refusing to extract '{member.name}': symlinks/hardlinks are not allowed")
        member_path = os.path.realpath(os.path.join(dest_real, member.name))
        if member_path != dest_real and not member_path.startswith(dest_real + os.sep):
            raise ValueError(f"Refusing to extract '{member.name}': path escapes destination directory")
    tar.extractall(path=dest_real)
