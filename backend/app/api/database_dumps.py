"""API for logical database dumps (engine-native pg_dump / RDB / snapshot /
SQLite exports), stored in the same S3 target as Velero backups.

Distinct from ``api/backups.py`` (Velero volume snapshots): these are portable
dump files the user can download, upload, and restore in-place.
"""
from fastapi import (
    APIRouter, Depends, HTTPException, Request, UploadFile, File, Form, Query,
)
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from typing import List, Optional, Tuple
import io
import logging

from app import schemas, models
from app.database import get_db
from app.services import (
    auth_service, backup_service, cluster_service, db_dump_service, dump_config_service,
)
from app.services.platform_settings_service import get_default_namespace

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/database-dumps", tags=["database-dumps"])


def _get_cluster_credentials(db: Session):
    cluster_info = cluster_service.get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")
    return cluster_info["api_url"], cluster_info["token"]


def _optional_cluster_credentials(db: Session) -> Tuple[str, str]:
    """Cluster credentials, or empty strings when none is connected.

    The config endpoints must not 400 without a cluster: an unreachable or
    unconfigured cluster is one of the things you use them to diagnose.
    """
    cluster_info = cluster_service.get_current_cluster_info(db)
    if not cluster_info:
        return "", ""
    return cluster_info["api_url"], cluster_info["token"]


def _require_driver(db_name: str, method: str) -> None:
    if not db_dump_service.get_driver(db_name, method):
        raise HTTPException(
            status_code=404,
            detail=f"No '{method}' dump driver for '{db_name}'")


# --------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------

@router.get("/dumpable", response_model=List[schemas.DumpableTarget])
def get_dumpable(db: Session = Depends(get_db)):
    """Installed databases/apps that support logical dump/restore."""
    api_url, token = _optional_cluster_credentials(db)
    return [
        schemas.DumpableTarget(**d)
        for d in db_dump_service.list_dumpable(db, api_url, token)
    ]


# --------------------------------------------------------------------------
# Dump target configuration (diagnose + override)
#
# Registered above the `/{dump_id}` routes. The `config/` path segment is
# required, not cosmetic: a bare `/{db_name}` would collide with
# `GET /{dump_id}: int` and 422 on a non-numeric name.
# --------------------------------------------------------------------------

@router.get("/config/{db_name}", response_model=schemas.DumpConfigDiagnosis)
def get_dump_config(
    db_name: str,
    method: str = Query("db"),
    probe: bool = Query(True, description="Probe the live cluster"),
    db: Session = Depends(get_db),
):
    """How a dump for this target resolves — and why it will or won't work.

    Returns 200 even with no cluster connected or a failed probe; the static
    half of the resolution plus ``verdict``/``probe_error`` is exactly what you
    need in that case.
    """
    _require_driver(db_name, method)
    api_url, token = _optional_cluster_credentials(db)
    return dump_config_service.diagnose(db, db_name, method, api_url, token, probe)


@router.put("/config/{db_name}", response_model=schemas.DumpConfigDiagnosis)
def put_dump_config(
    db_name: str,
    req: schemas.DumpConfigOverrideRequest,
    request: Request,
    method: str = Query("db"),
    db: Session = Depends(get_db),
):
    """Replace this target's locator override, then re-diagnose.

    A full replace — omitted fields are cleared. Returns a *fresh* diagnosis so
    a client sees the effect (e.g. "now matches pod X") in one round trip.
    """
    _require_driver(db_name, method)
    errors = dump_config_service.validate_override(db_name, method, req)
    if errors:
        raise HTTPException(status_code=400, detail={
            "detail": "; ".join(f"{k}: {v}" for k, v in sorted(errors.items())),
            "field_errors": errors,
        })
    dump_config_service.upsert_override(
        db, db_name, method, req,
        updated_by=auth_service.get_actor_label(request))
    api_url, token = _optional_cluster_credentials(db)
    return dump_config_service.diagnose(db, db_name, method, api_url, token)


@router.delete("/config/{db_name}", response_model=schemas.DumpConfigDiagnosis)
def delete_dump_config(
    db_name: str,
    method: str = Query("db"),
    db: Session = Depends(get_db),
):
    """Clear this target's override entirely and re-diagnose."""
    _require_driver(db_name, method)
    dump_config_service.delete_override(db, db_name, method)
    api_url, token = _optional_cluster_credentials(db)
    return dump_config_service.diagnose(db, db_name, method, api_url, token)


@router.post("/config/{db_name}/reveal", response_model=schemas.DumpConfigReveal)
def reveal_dump_config(
    db_name: str,
    request: Request,
    method: str = Query("db"),
    db: Session = Depends(get_db),
):
    """Admin-only: the unredacted credentials and dump/restore commands.

    A POST rather than a GET on purpose. ``authz_middleware`` rejects viewers on
    any non-GET *before* consulting its read-only prefix allowlist, so this can
    never be opened up to viewers by adding this router's prefix to that list.
    It also keeps the plaintext out of browser history and proxy access logs.
    """
    _require_driver(db_name, method)
    api_url, token = _optional_cluster_credentials(db)
    user = getattr(request.state, "user", None)
    logger.warning("Dump credential reveal: %s (method=%s) by %s",
                   db_name, method, user or "unknown")
    return dump_config_service.reveal(db, db_name, method, api_url, token)


# --------------------------------------------------------------------------
# Dumps
# --------------------------------------------------------------------------

@router.get("", response_model=List[schemas.DatabaseDumpResponse])
def list_dumps(
    db_name: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    q = db.query(models.DatabaseDump)
    if db_name:
        q = q.filter(models.DatabaseDump.db_name == db_name)
    return q.order_by(models.DatabaseDump.id.desc()).all()


@router.post("", response_model=schemas.DatabaseDumpResponse)
def create_dump(
    req: schemas.CreateDumpRequest,
    db: Session = Depends(get_db),
):
    api_url, token = _get_cluster_credentials(db)
    ready, reason = backup_service.is_s3_ready(api_url, token, db=db)
    if not ready:
        raise HTTPException(status_code=400, detail=reason)
    if not db_dump_service.get_driver(req.db_name, req.method):
        raise HTTPException(status_code=400, detail=f"'{req.db_name}' ({req.method}) is not dumpable")
    try:
        return db_dump_service.start_dump(
            db, api_url, token, req.db_name, method=req.method, target_id=req.target_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/{dump_id}", response_model=schemas.DatabaseDumpResponse)
def get_dump(dump_id: int, db: Session = Depends(get_db)):
    dump = db.query(models.DatabaseDump).filter(models.DatabaseDump.id == dump_id).first()
    if not dump:
        raise HTTPException(status_code=404, detail="Dump not found")
    return dump


@router.delete("/{dump_id}", response_model=schemas.BackupActionResponse)
def delete_dump(dump_id: int, db: Session = Depends(get_db)):
    dump = db.query(models.DatabaseDump).filter(models.DatabaseDump.id == dump_id).first()
    if not dump:
        raise HTTPException(status_code=404, detail="Dump not found")
    if dump.object_key:
        target = backup_service.get_target(db, dump.target_id)
        target = backup_service.hydrate_target_credentials(db, target)
        if target:
            try:
                db_dump_service.delete_dump_object(target, dump.object_key)
            except Exception as exc:
                logger.warning("Could not delete dump object %s: %s", dump.object_key, exc)
    db.delete(dump)
    db.commit()
    return schemas.BackupActionResponse(success=True, message="Dump deleted")


@router.get("/{dump_id}/download")
def download_dump(dump_id: int, db: Session = Depends(get_db)):
    dump = db.query(models.DatabaseDump).filter(models.DatabaseDump.id == dump_id).first()
    if not dump:
        raise HTTPException(status_code=404, detail="Dump not found")
    if not dump.object_key:
        raise HTTPException(status_code=409, detail="Dump has no stored file yet")
    target = backup_service.get_target(db, dump.target_id)
    target = backup_service.hydrate_target_credentials(db, target)
    try:
        data = db_dump_service.fetch_dump(target, dump.object_key)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=f"Dump object not found: {exc}")
    filename = f"{dump.db_name}-{dump.id}.{dump.ext or 'dump'}"
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/import", response_model=schemas.DatabaseDumpResponse)
async def import_dump(
    file: UploadFile = File(...),
    db_name: str = Form(...),
    method: str = Form("db"),
    target_id: Optional[int] = Form(None),
    db: Session = Depends(get_db),
):
    """Upload an existing dump file and register it for restore."""
    driver = db_dump_service.get_driver(db_name, method)
    if not driver:
        raise HTTPException(status_code=400, detail=f"'{db_name}' ({method}) is not dumpable")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")
    target = db_dump_service._resolve_target(db, target_id)
    info = next((d for d in db_dump_service.list_dumpable(db)
                 if d["db_name"] == db_name and d["method"] == method), None)
    namespace = (info or {}).get("namespace") or get_default_namespace(db)
    key = db_dump_service.dump_object_key(db_name, driver.ext, method)
    size = db_dump_service.upload_dump(target, key, data)
    dump = models.DatabaseDump(
        db_name=db_name, method=method, engine=driver.engine, namespace=namespace,
        target_id=target.id, object_key=key, ext=driver.ext,
        status="completed", size_bytes=size, is_imported=True,
    )
    db.add(dump)
    db.commit()
    db.refresh(dump)
    return dump


# --------------------------------------------------------------------------
# Restores
# --------------------------------------------------------------------------

@router.post("/restore", response_model=schemas.DatabaseDumpRestoreResponse)
def restore_dump(
    req: schemas.CreateDumpRestoreRequest,
    db: Session = Depends(get_db),
):
    api_url, token = _get_cluster_credentials(db)
    dump = db.query(models.DatabaseDump).filter(models.DatabaseDump.id == req.dump_id).first()
    if not dump:
        raise HTTPException(status_code=404, detail="Dump not found")
    if dump.status != "completed" or not dump.object_key:
        raise HTTPException(status_code=409, detail="Dump is not ready to restore")
    try:
        return db_dump_service.start_restore(db, api_url, token, dump, target_db=req.target_db)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/restores/all", response_model=List[schemas.DatabaseDumpRestoreResponse])
def list_restores(db: Session = Depends(get_db)):
    return db.query(models.DatabaseDumpRestore).order_by(
        models.DatabaseDumpRestore.id.desc()).all()


@router.get("/restores/{restore_id}", response_model=schemas.DatabaseDumpRestoreResponse)
def get_restore(restore_id: int, db: Session = Depends(get_db)):
    row = db.query(models.DatabaseDumpRestore).filter(
        models.DatabaseDumpRestore.id == restore_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Restore job not found")
    return row
