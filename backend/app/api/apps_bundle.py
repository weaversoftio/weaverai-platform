"""
Upload and apply WeaverAI AppsBundle archives.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.services import apps_bundle_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/apps-bundle", tags=["apps-bundle"])


def _parse_bool(v: str, default: bool = True) -> bool:
    if v is None or v == "":
        return default
    return str(v).strip().lower() in ("1", "true", "yes", "on")


@router.post("/preview")
async def preview_apps_bundle(file: UploadFile = File(...)):
    """Extract bundle and return manifest.json without modifying the catalog."""
    suffix = ".tar.gz" if file.filename and file.filename.endswith(".gz") else ".tar"
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp_path = tmp.name
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                tmp.write(chunk)

        with tempfile.TemporaryDirectory(prefix="weaverai-apps-preview-") as ext:
            root = apps_bundle_service.extract_bundle_tar(Path(tmp_path), Path(ext))
            manifest = apps_bundle_service.load_manifest(root)
        return {"success": True, "manifest": manifest}
    except Exception as e:
        logger.exception("Apps bundle preview failed")
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)


@router.post("/apply")
async def apply_apps_bundle(
    file: UploadFile = File(...),
    registry_host: str = Form(...),
    registry_user: Optional[str] = Form(None),
    registry_password: Optional[str] = Form(None),
    dest_tls_verify: str = Form("true"),
    old_registry_prefix: str = Form(settings.weaverai_registry_host),
    push_images: str = Form("true"),
    sync_catalog: str = Form("true"),
    rewrite_images: str = Form("true"),
    selected_paths_json: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    """Apply AppsBundle: push images, sync files into catalog, rewrite registry host in YAML."""

    selected: Optional[List[str]] = None
    if selected_paths_json and selected_paths_json.strip():
        try:
            parsed = json.loads(selected_paths_json)
            if not isinstance(parsed, list):
                raise ValueError("selected_paths_json must be a JSON array of strings")
            selected = [str(x) for x in parsed]
        except json.JSONDecodeError as e:
            raise HTTPException(status_code=400, detail=f"Invalid selected_paths_json: {e}")

    suffix = ".tar.gz" if file.filename and file.filename.endswith(".gz") else ".tar"
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp_path = tmp.name
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                tmp.write(chunk)

        result = await apps_bundle_service.apply_apps_bundle(
            db,
            Path(tmp_path),
            registry_host=registry_host.strip(),
            registry_user=(registry_user or "").strip() or None,
            registry_password=registry_password or None,
            dest_tls_verify=_parse_bool(dest_tls_verify, True),
            old_registry_prefix=old_registry_prefix.strip() or settings.weaverai_registry_host,
            push_images=_parse_bool(push_images, True),
            sync_catalog=_parse_bool(sync_catalog, True),
            rewrite_images=_parse_bool(rewrite_images, True),
            selected_paths=selected,
        )
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Apps bundle apply failed")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)
