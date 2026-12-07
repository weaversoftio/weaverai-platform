"""
Push container images from docker-archive tar files using skopeo (no Docker daemon).
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


def image_to_registry_target(source_reference: str, target_registry: str) -> str:
    """
    Map a loaded image name (e.g. library/nginx:latest or repo/app:1.2) to
    target_registry/repo/app:tag (same rule as Installation/install.sh).
    """
    if ":" in source_reference:
        no_tag, tag = source_reference.rsplit(":", 1)
    else:
        no_tag, tag = source_reference, "latest"
    remainder = no_tag.split("/", 1)[-1] if "/" in no_tag else no_tag
    return f"{target_registry.rstrip('/')}/{remainder}:{tag}"


async def _run_skopeo(args: List[str]) -> Tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        "skopeo",
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    # returncode is always set after communicate(); coerce for the type checker.
    return proc.returncode or 0, stdout.decode(), stderr.decode()


async def inspect_docker_archive(tar_path: str) -> Dict[str, Any]:
    code, out, err = await _run_skopeo(
        ["inspect", f"docker-archive:{tar_path}"]
    )
    if code != 0:
        raise RuntimeError(err.strip() or out.strip() or "skopeo inspect failed")
    return json.loads(out)


async def list_repo_tags_from_archive(tar_path: str) -> List[str]:
    data = await inspect_docker_archive(tar_path)
    tags = data.get("RepoTags") or []
    if isinstance(tags, list):
        return [t for t in tags if isinstance(t, str) and t]
    return []


async def push_docker_archive_to_registry(
    tar_path: str,
    target_registry: str,
    *,
    dest_creds: Optional[str] = None,
    dest_tls_verify: bool = True,
) -> Dict[str, Any]:
    """
    Push all RepoTags found in the archive to target_registry with remapped names.
    """
    path = Path(tar_path)
    if not path.is_file():
        return {"success": False, "error": f"Missing image tar: {tar_path}"}

    try:
        tags = await list_repo_tags_from_archive(str(path))
    except Exception as e:
        logger.exception("skopeo inspect docker-archive failed")
        return {"success": False, "error": str(e)}

    if not tags:
        return {"success": False, "error": "No RepoTags in docker-archive"}

    pushes: List[Dict[str, Any]] = []
    for src in tags:
        dest_ref = image_to_registry_target(src, target_registry)
        dest = f"docker://{dest_ref}"
        args = ["copy"]
        if not dest_tls_verify:
            args.append("--dest-tls-verify=false")
        if dest_creds:
            args.append(f"--dest-creds={dest_creds}")
        args.extend([f"docker-archive:{path}", dest])

        code, _out, err = await _run_skopeo(args)
        if code != 0:
            return {
                "success": False,
                "error": err.strip() or "skopeo copy failed",
                "failed_source": src,
                "failed_dest": dest_ref,
                "pushes": pushes,
            }
        pushes.append({"source": src, "dest": dest_ref})

    return {"success": True, "pushes": pushes}


async def push_docker_archive_to_single_ref(
    tar_path: str,
    dest_ref: str,
    *,
    dest_creds: Optional[str] = None,
    dest_tls_verify: bool = False,
) -> Dict[str, Any]:
    """Push archive contents to a single docker:// destination (Management UI)."""
    path = Path(tar_path)
    if not path.is_file():
        return {"success": False, "error": f"Missing image tar: {tar_path}"}

    args = ["copy"]
    if not dest_tls_verify:
        args.append("--dest-tls-verify=false")
    if dest_creds:
        args.append(f"--dest-creds={dest_creds}")
    args.extend([f"docker-archive:{path}", f"docker://{dest_ref.lstrip('/')}"])

    code, _out, err = await _run_skopeo(args)
    if code != 0:
        return {
            "success": False,
            "error": err.strip() or "skopeo copy failed",
            "command": "skopeo " + " ".join(args),
        }
    return {
        "success": True,
        "repository": dest_ref.rsplit(":", 1)[0] if ":" in dest_ref else dest_ref,
        "tag": dest_ref.rsplit(":", 1)[-1] if ":" in dest_ref else "latest",
        "message": f"Image pushed to {dest_ref}",
    }


def rewrite_registry_in_text(content: str, old_host: str, new_host: str) -> str:
    """Replace registry host occurrences (plain string replace)."""
    if not old_host or not new_host or old_host == new_host:
        return content
    return content.replace(old_host, new_host)


def rewrite_yaml_tree_for_registry(root: Path, old_host: str, new_host: str) -> int:
    """Rewrite .yaml/.yml files under root. Skips Helm templates/. Returns files changed."""
    if old_host == new_host:
        return 0
    changed = 0
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        if p.suffix.lower() not in (".yaml", ".yml"):
            continue
        if "templates" in p.parts:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if old_host not in text:
            continue
        new_text = rewrite_registry_in_text(text, old_host, new_host)
        if new_text != text:
            p.write_text(new_text, encoding="utf-8")
            changed += 1
    return changed
