from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from typing import List, Optional
import io
import logging

from app import schemas, models
from app.database import get_db
from app.services import backup_service, cluster_service, installation_service
from app.services.platform_settings_service import get_default_namespace

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/backups", tags=["backups"])
restores_router = APIRouter(prefix="/api/restores", tags=["restores"])


def _get_cluster_credentials(db: Session):
    cluster_info = cluster_service.get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")
    return cluster_info["api_url"], cluster_info["token"]


# --------------------------------------------------------------------------
# Capabilities & Velero install
# --------------------------------------------------------------------------

@router.get("/capabilities", response_model=schemas.BackupCapabilities)
def get_capabilities(db: Session = Depends(get_db)):
    """Report whether Velero is installed and whether CSI snapshots are available."""
    api_url, token = _get_cluster_credentials(db)
    installed = backup_service.velero_installed(api_url, token)
    classes: List[str] = []
    if installed:
        try:
            classes = backup_service.detect_volume_snapshot_classes(
                backup_service.custom_api(api_url, token)
            )
        except Exception as exc:
            logger.warning("VolumeSnapshotClass detection failed: %s", exc)
    s3_ready, s3_reason = backup_service.is_s3_ready(api_url, token, db=db)
    return schemas.BackupCapabilities(
        velero_installed=installed,
        csi_available=len(classes) > 0,
        volume_snapshot_classes=classes,
        s3_ready=s3_ready,
        s3_reason=s3_reason,
    )


@router.post("/install-velero", response_model=schemas.BackupActionResponse)
def install_velero(db: Session = Depends(get_db)):
    """Trigger installation of the Velero common-bs component."""
    api_url, token = _get_cluster_credentials(db)
    info = component_defaults("velero")
    started = installation_service.start_installation(
        db=db, component_name="velero", cluster_api_url=api_url,
        cluster_token=token, variables=info, component_type="common-bs",
    )
    if not started:
        raise HTTPException(status_code=409, detail="Velero installation already in progress")
    backup_service.ensure_default_garage_target(db)
    return schemas.BackupActionResponse(success=True, message="Velero installation started")


def component_defaults(name: str) -> dict:
    """Collect default pipeline variables for a component (best effort)."""
    from app.services import component_service
    try:
        variables = component_service.get_common_bs_component_variables(name)
        pipeline_vars = variables.get("pipeline_vars", {})
        return {k: v["default"] for k, v in pipeline_vars.items() if "default" in v}
    except Exception:
        return {}


# --------------------------------------------------------------------------
# Storage targets
# --------------------------------------------------------------------------

@router.get("/targets", response_model=List[schemas.BackupStorageTargetResponse])
def list_targets(db: Session = Depends(get_db)):
    return db.query(models.BackupStorageTarget).all()


@router.post("/targets", response_model=schemas.BackupStorageTargetResponse)
def create_target(
    req: schemas.BackupStorageTargetCreate,
    db: Session = Depends(get_db),
):
    if db.query(models.BackupStorageTarget).filter(models.BackupStorageTarget.name == req.name).first():
        raise HTTPException(status_code=409, detail=f"Target '{req.name}' already exists")
    if req.is_default:
        for t in db.query(models.BackupStorageTarget).filter(models.BackupStorageTarget.is_default == True).all():  # noqa: E712
            t.is_default = False
    target = models.BackupStorageTarget(**req.model_dump())
    db.add(target)
    db.commit()
    db.refresh(target)
    return target


@router.put("/targets/{target_id}", response_model=schemas.BackupStorageTargetResponse)
def update_target(
    target_id: int,
    req: schemas.BackupStorageTargetUpdate,
    db: Session = Depends(get_db),
):
    target = db.query(models.BackupStorageTarget).filter(models.BackupStorageTarget.id == target_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="Target not found")
    updates = req.model_dump(exclude_unset=True)
    if updates.get("name") and updates["name"] != target.name:
        if db.query(models.BackupStorageTarget).filter(models.BackupStorageTarget.name == updates["name"]).first():
            raise HTTPException(status_code=409, detail=f"Target '{updates['name']}' already exists")
    if updates.get("is_default"):
        for t in db.query(models.BackupStorageTarget).filter(models.BackupStorageTarget.is_default == True).all():  # noqa: E712
            t.is_default = False
    for field in ("name", "type", "endpoint", "bucket", "region", "is_default"):
        if field in updates and updates[field] is not None:
            setattr(target, field, updates[field])
    # Credentials are write-only and only touched when a non-empty value is sent.
    if updates.get("access_key"):
        target.access_key = updates["access_key"]
    if updates.get("secret_key"):
        target.secret_key = updates["secret_key"]
    db.commit()
    db.refresh(target)
    return target


@router.delete("/targets/{target_id}", response_model=schemas.BackupActionResponse)
def delete_target(target_id: int, db: Session = Depends(get_db)):
    target = db.query(models.BackupStorageTarget).filter(models.BackupStorageTarget.id == target_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="Target not found")
    db.delete(target)
    db.commit()
    return schemas.BackupActionResponse(success=True, message="Target deleted")


# --------------------------------------------------------------------------
# Schedules
# --------------------------------------------------------------------------

@router.get("/schedules", response_model=List[schemas.BackupScheduleResponse])
def list_schedules(db: Session = Depends(get_db)):
    return db.query(models.BackupSchedule).all()


@router.post("/schedules", response_model=schemas.BackupScheduleResponse)
def create_schedule(
    req: schemas.BackupScheduleCreate,
    db: Session = Depends(get_db),
):
    api_url, token = _get_cluster_credentials(db)
    try:
        return backup_service.create_schedule(
            db=db, api=backup_service.custom_api(api_url, token),
            app_name=req.app_name, cron=req.cron, mode=req.mode,
            target_id=req.target_id, ttl=req.ttl,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.put("/schedules/{schedule_id}", response_model=schemas.BackupScheduleResponse)
def update_schedule(
    schedule_id: int,
    req: schemas.BackupScheduleUpdate,
    db: Session = Depends(get_db),
):
    schedule = db.query(models.BackupSchedule).filter(models.BackupSchedule.id == schedule_id).first()
    if not schedule:
        raise HTTPException(status_code=404, detail="Schedule not found")
    for field, value in req.model_dump(exclude_unset=True).items():
        setattr(schedule, field, value)
    db.commit()
    db.refresh(schedule)
    return schedule


@router.delete("/schedules/{schedule_id}", response_model=schemas.BackupActionResponse)
def delete_schedule(schedule_id: int, db: Session = Depends(get_db)):
    schedule = db.query(models.BackupSchedule).filter(models.BackupSchedule.id == schedule_id).first()
    if not schedule:
        raise HTTPException(status_code=404, detail="Schedule not found")
    api_url, token = _get_cluster_credentials(db)
    try:
        backup_service.delete_velero_cr(
            backup_service.custom_api(api_url, token), "Schedule", schedule.velero_schedule_name
        )
    except Exception as exc:
        logger.warning("Could not delete Schedule CR: %s", exc)
    db.delete(schedule)
    db.commit()
    return schemas.BackupActionResponse(success=True, message="Schedule deleted")


# --------------------------------------------------------------------------
# Import (must precede /{backup_id})
# --------------------------------------------------------------------------

@router.post("/import", response_model=schemas.AppBackupResponse)
async def import_backup(
    file: UploadFile = File(...),
    app_name: str = "imported",
    target_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    """Upload a .weaverbackup archive, unpack it into the bucket, register it."""
    target = backup_service.get_target(db, target_id)
    if target is None:
        raise HTTPException(status_code=400, detail="No backup storage target configured")
    data = await file.read()
    try:
        s3 = backup_service.s3_client(target)
        velero_name = backup_service.import_backup_archive(s3, target.bucket, data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Import failed: {exc}")

    if db.query(models.AppBackup).filter(models.AppBackup.velero_backup_name == velero_name).first():
        raise HTTPException(status_code=409, detail=f"Backup '{velero_name}' already registered")

    backup = models.AppBackup(
        app_name=app_name, namespace=get_default_namespace(db), velero_backup_name=velero_name,
        mode="fs", target_id=target.id, status="completed", is_imported=True,
    )
    db.add(backup)
    db.commit()
    db.refresh(backup)
    return backup


# --------------------------------------------------------------------------
# On-demand backups
# --------------------------------------------------------------------------

@router.get("", response_model=List[schemas.AppBackupResponse])
def list_backups(db: Session = Depends(get_db)):
    return db.query(models.AppBackup).order_by(models.AppBackup.id.desc()).all()


@router.post("", response_model=schemas.AppBackupResponse)
def create_backup(
    req: schemas.CreateBackupRequest,
    db: Session = Depends(get_db),
):
    api_url, token = _get_cluster_credentials(db)
    ready, reason = backup_service.is_s3_ready(api_url, token, db=db)
    if not ready:
        raise HTTPException(status_code=400, detail=reason)
    try:
        return backup_service.start_backup(
            db=db, api_url=api_url, token=token,
            app_name=req.app_name, mode=req.mode, target_id=req.target_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/{backup_id}", response_model=schemas.AppBackupResponse)
def get_backup(backup_id: int, db: Session = Depends(get_db)):
    backup = db.query(models.AppBackup).filter(models.AppBackup.id == backup_id).first()
    if not backup:
        raise HTTPException(status_code=404, detail="Backup not found")
    return backup


@router.delete("/{backup_id}", response_model=schemas.BackupActionResponse)
def delete_backup(backup_id: int, db: Session = Depends(get_db)):
    backup = db.query(models.AppBackup).filter(models.AppBackup.id == backup_id).first()
    if not backup:
        raise HTTPException(status_code=404, detail="Backup not found")
    api_url, token = _get_cluster_credentials(db)
    backup_service.delete_backup(db, api_url, token, backup)
    return schemas.BackupActionResponse(success=True, message="Backup deleted")


@router.get("/{backup_id}/download")
def download_backup(backup_id: int, db: Session = Depends(get_db)):
    """Stream the backup's objects as a single .weaverbackup tarball."""
    backup = db.query(models.AppBackup).filter(models.AppBackup.id == backup_id).first()
    if not backup:
        raise HTTPException(status_code=404, detail="Backup not found")
    target = backup_service.get_target(db, backup.target_id)
    if target is None:
        raise HTTPException(status_code=400, detail="Backup has no storage target")
    try:
        s3 = backup_service.s3_client(target)
        data = backup_service.download_backup_archive(s3, target.bucket, backup.velero_backup_name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Download failed: {exc}")

    filename = f"{backup.velero_backup_name}.weaverbackup"
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# --------------------------------------------------------------------------
# Restores
# --------------------------------------------------------------------------

@restores_router.get("", response_model=List[schemas.RestoreJobResponse])
def list_restores(db: Session = Depends(get_db)):
    return db.query(models.RestoreJob).order_by(models.RestoreJob.id.desc()).all()


@restores_router.post("", response_model=schemas.RestoreJobResponse)
def create_restore(
    req: schemas.CreateRestoreRequest,
    db: Session = Depends(get_db),
):
    api_url, token = _get_cluster_credentials(db)
    try:
        return backup_service.start_restore(
            db=db, api_url=api_url, token=token,
            source_backup_name=req.source_backup_name,
            target_namespace=req.target_namespace, mode=req.mode,
            target_cluster_id=req.target_cluster_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@restores_router.get("/{restore_id}", response_model=schemas.RestoreJobResponse)
def get_restore(restore_id: int, db: Session = Depends(get_db)):
    restore = db.query(models.RestoreJob).filter(models.RestoreJob.id == restore_id).first()
    if not restore:
        raise HTTPException(status_code=404, detail="Restore not found")
    return restore
