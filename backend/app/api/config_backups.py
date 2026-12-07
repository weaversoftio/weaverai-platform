"""API for app configuration backups (Kubernetes ConfigMaps + Secrets),
stored in the same S3 target as Velero backups and DB dumps.

Sibling of ``api/database_dumps.py``: DB dumps back up an app's *data*; these
back up how an app is *configured* — a portable gzipped YAML of its
label-scoped ConfigMaps and Secrets that you can download, upload, and restore.
"""
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from typing import List, Optional
import io
import logging

from app import schemas, models
from app.database import get_db
from app.services import config_backup_service, backup_service, cluster_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/config-backups", tags=["config-backups"])


def _get_cluster_credentials(db: Session):
    cluster_info = cluster_service.get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")
    return cluster_info["api_url"], cluster_info["token"]


# --------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------

@router.get("/backupable", response_model=List[schemas.ConfigBackupableTarget])
def get_backupable(db: Session = Depends(get_db)):
    """Installed apps whose Kubernetes config (ConfigMaps + Secrets) can be backed up."""
    return [schemas.ConfigBackupableTarget(**b) for b in config_backup_service.list_backupable(db)]


# --------------------------------------------------------------------------
# Backups
# --------------------------------------------------------------------------

@router.get("", response_model=List[schemas.AppConfigBackupResponse])
def list_backups(
    app_name: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    q = db.query(models.AppConfigBackup)
    if app_name:
        q = q.filter(models.AppConfigBackup.app_name == app_name)
    return q.order_by(models.AppConfigBackup.id.desc()).all()


@router.post("", response_model=schemas.AppConfigBackupResponse)
def create_backup(
    req: schemas.CreateConfigBackupRequest,
    db: Session = Depends(get_db),
):
    api_url, token = _get_cluster_credentials(db)
    ready, reason = backup_service.is_s3_ready(api_url, token, db=db)
    if not ready:
        raise HTTPException(status_code=400, detail=reason)
    try:
        return config_backup_service.start_backup(db, api_url, token, req.app_name, target_id=req.target_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/{backup_id}", response_model=schemas.AppConfigBackupResponse)
def get_backup(backup_id: int, db: Session = Depends(get_db)):
    row = db.query(models.AppConfigBackup).filter(models.AppConfigBackup.id == backup_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Config backup not found")
    return row


@router.delete("/{backup_id}", response_model=schemas.BackupActionResponse)
def delete_backup(backup_id: int, db: Session = Depends(get_db)):
    row = db.query(models.AppConfigBackup).filter(models.AppConfigBackup.id == backup_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Config backup not found")
    if row.object_key:
        target = backup_service.get_target(db, row.target_id)
        target = backup_service.hydrate_target_credentials(db, target)
        if target:
            try:
                config_backup_service.delete_config_object(target, row.object_key)
            except Exception as exc:
                logger.warning("Could not delete config object %s: %s", row.object_key, exc)
    db.delete(row)
    db.commit()
    return schemas.BackupActionResponse(success=True, message="Config backup deleted")


@router.get("/{backup_id}/download")
def download_backup(backup_id: int, db: Session = Depends(get_db)):
    row = db.query(models.AppConfigBackup).filter(models.AppConfigBackup.id == backup_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Config backup not found")
    if not row.object_key:
        raise HTTPException(status_code=409, detail="Backup has no stored file yet")
    target = backup_service.get_target(db, row.target_id)
    target = backup_service.hydrate_target_credentials(db, target)
    try:
        data = config_backup_service.fetch_config(target, row.object_key)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=f"Config object not found: {exc}")
    filename = f"{row.app_name}-config-{row.id}.{row.ext or 'yaml.gz'}"
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/gzip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/import", response_model=schemas.AppConfigBackupResponse)
async def import_backup(
    file: UploadFile = File(...),
    app_name: str = Form(...),
    target_id: Optional[int] = Form(None),
    db: Session = Depends(get_db),
):
    """Upload an existing config backup archive and register it for restore."""
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")
    target = config_backup_service._resolve_target(db, target_id)
    info = config_backup_service._resolve_backupable(db, app_name)
    key = config_backup_service.config_object_key(app_name)
    size = config_backup_service.upload_config(target, key, data)
    row = models.AppConfigBackup(
        app_name=app_name,
        namespace=info["namespace"],
        label_selector=config_backup_service.selector_for(app_name),
        target_id=target.id,
        object_key=key,
        ext=config_backup_service.EXT,
        status="completed",
        size_bytes=size,
        is_imported=True,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


# --------------------------------------------------------------------------
# Restores
# --------------------------------------------------------------------------

@router.post("/restore", response_model=schemas.AppConfigRestoreResponse)
def restore_backup(
    req: schemas.CreateConfigRestoreRequest,
    db: Session = Depends(get_db),
):
    api_url, token = _get_cluster_credentials(db)
    backup = db.query(models.AppConfigBackup).filter(
        models.AppConfigBackup.id == req.backup_id).first()
    if not backup:
        raise HTTPException(status_code=404, detail="Config backup not found")
    if backup.status != "completed" or not backup.object_key:
        raise HTTPException(status_code=409, detail="Config backup is not ready to restore")
    try:
        return config_backup_service.start_restore(
            db, api_url, token, backup, target_namespace=req.target_namespace)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/restores/all", response_model=List[schemas.AppConfigRestoreResponse])
def list_restores(db: Session = Depends(get_db)):
    return db.query(models.AppConfigRestore).order_by(
        models.AppConfigRestore.id.desc()).all()


@router.get("/restores/{restore_id}", response_model=schemas.AppConfigRestoreResponse)
def get_restore(restore_id: int, db: Session = Depends(get_db)):
    row = db.query(models.AppConfigRestore).filter(
        models.AppConfigRestore.id == restore_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Restore job not found")
    return row
