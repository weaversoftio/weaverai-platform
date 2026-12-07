"""
Extract AppsBundle archives, optionally push images and sync catalog files.
"""
from __future__ import annotations

import json
import logging
import shutil
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from sqlalchemy.orm import Session

from app import models
from app.catalog_paths import get_catalog_root
from app.config import settings
from app.services.archive_utils import safe_extract_tar
from app.services.registry_push import (
    push_docker_archive_to_registry,
    rewrite_yaml_tree_for_registry,
)

logger = logging.getLogger(__name__)


def _find_bundle_root(extract_dir: Path) -> Path:
    """Locate directory containing manifest.json (bundle root)."""
    for p in extract_dir.rglob("manifest.json"):
        return p.parent
    raise FileNotFoundError("manifest.json not found in archive")


def load_manifest(bundle_root: Path) -> Dict[str, Any]:
    mf = bundle_root / "manifest.json"
    if not mf.is_file():
        raise FileNotFoundError("manifest.json missing")
    return json.loads(mf.read_text(encoding="utf-8"))


def extract_bundle_tar(tar_path: Path, dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_path, "r:*") as tf:
        safe_extract_tar(tf, dest)
    return _find_bundle_root(dest)


async def apply_apps_bundle(
    db: Session,
    bundle_tar_path: Path,
    *,
    registry_host: str,
    registry_user: Optional[str] = None,
    registry_password: Optional[str] = None,
    dest_tls_verify: bool = True,
    old_registry_prefix: str = settings.weaverai_registry_host,
    push_images: bool = True,
    sync_catalog: bool = True,
    rewrite_images: bool = True,
    selected_paths: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Apply bundle from a .tar.gz on disk.

    selected_paths: manifest component paths (e.g. chat/open-webui). None = all.
    """
    catalog = get_catalog_root()
    selected: Optional[Set[str]] = set(selected_paths) if selected_paths else None

    with tempfile.TemporaryDirectory(prefix="weaverai-apps-bundle-") as tmp:
        tmp_path = Path(tmp)
        bundle_root = extract_bundle_tar(bundle_tar_path, tmp_path)
        manifest = load_manifest(bundle_root)
        components: List[Dict[str, Any]] = manifest.get("components") or []

        if selected is not None:
            components = [c for c in components if c.get("path") in selected]

        dest_creds = None
        if registry_user and registry_password:
            dest_creds = f"{registry_user}:{registry_password}"

        push_results: List[Dict[str, Any]] = []
        if push_images and registry_host:
            for c in components:
                if not c.get("has_image_tar"):
                    continue
                rel = c.get("path") or ""
                tar_file = bundle_root / rel / "image.tar"
                if not tar_file.is_file():
                    push_results.append(
                        {"path": rel, "success": False, "error": "image.tar missing"}
                    )
                    continue
                r = await push_docker_archive_to_registry(
                    str(tar_file),
                    registry_host,
                    dest_creds=dest_creds,
                    dest_tls_verify=dest_tls_verify,
                )
                push_results.append({"path": rel, **r})

        synced_paths: List[str] = []
        if sync_catalog:
            for c in components:
                rel = (c.get("path") or "").strip().strip("/")
                if not rel:
                    continue
                src = bundle_root / rel
                if not src.is_dir():
                    continue
                dst = catalog / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(src, dst, dirs_exist_ok=True)
                synced_paths.append(rel)

        rewrite_count = 0
        if rewrite_images and registry_host and old_registry_prefix != registry_host:
            for rel in synced_paths:
                rewrite_count += rewrite_yaml_tree_for_registry(
                    catalog / rel, old_registry_prefix, registry_host
                )

        cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()
        if cluster:
            cluster.default_image_registry = registry_host
            cluster.apps_bundle_version = manifest.get("bundle_name")
            cluster.apps_bundle_applied_at = datetime.now(timezone.utc)
            db.add(cluster)
            db.commit()

        return {
            "success": True,
            "manifest": {
                "bundle_name": manifest.get("bundle_name"),
                "created_at": manifest.get("created_at"),
                "component_count": len(components),
            },
            "push_results": push_results,
            "synced_paths": synced_paths,
            "rewrite_yaml_files": rewrite_count,
            "catalog_root": str(catalog),
        }
