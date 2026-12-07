"""Validation helpers for Model Gallery model/directory names."""
from __future__ import annotations

import re
from typing import Optional, Tuple

_GALLERY_DIR_RE = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
_K8S_NAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
_FORBIDDEN_SUBSTRINGS = ("..", "/", "\\")
_SHELL_METACHAR_RE = re.compile(r"[;&|`$<>(){}[\]!#*?~]")
_RESERVED_NAMES = frozenset({".imports", "imports"})


def validate_gallery_model_name(raw: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """
    Validate untrusted gallery model name input.

    Returns (directory_name, k8s_name, error_message).
    """
    value = (raw or "").strip()
    if not value:
        return None, None, "Model name is required"
    if len(value) > 63:
        return None, None, "Model name must be at most 63 characters"
    for bad in _FORBIDDEN_SUBSTRINGS:
        if bad in value:
            return None, None, f"Model name must not contain '{bad}'"
    if any(ch.isspace() or ord(ch) < 32 for ch in value):
        return None, None, "Model name must not contain whitespace or control characters"
    if _SHELL_METACHAR_RE.search(value):
        return None, None, "Model name contains unsupported characters"
    if value.startswith(".") or value.endswith("."):
        return None, None, "Model name must not start or end with a dot"
    lower = value.lower()
    if lower in _RESERVED_NAMES:
        return None, None, "Model name is reserved"
    if not _GALLERY_DIR_RE.fullmatch(lower):
        return None, None, (
            "Model name must be lowercase letters, numbers, and hyphens only "
            "(Kubernetes-safe slug)"
        )
    if not _K8S_NAME_RE.fullmatch(lower) or len(lower) > 63:
        return None, None, "Model name is not a valid Kubernetes identifier"
    return lower, lower, None


def gallery_model_host_path(base_path: str, directory_name: str) -> str:
    """Build an absolute host path guaranteed to stay under base_path."""
    base = (base_path or "").rstrip("/")
    if not base.startswith("/"):
        raise ValueError("gallery base path must be absolute")
    dir_name, _, err = validate_gallery_model_name(directory_name)
    if err or not dir_name:
        raise ValueError(err or "invalid directory name")
    return f"{base}/{dir_name}"
