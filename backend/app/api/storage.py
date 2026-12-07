"""Admin-only view of app data volumes (PVCs) and removal of unused ones.

``helm uninstall`` keeps an app's data volumes; these routes list them and let an admin
delete a volume that no pod mounts. See ``services/storage_service``.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app import schemas
from app.database import get_db
from app.services import storage_service as svc

router = APIRouter(prefix="/api/storage", tags=["storage"])


def _require_admin(request: Request) -> None:
    if getattr(request.state, "role", None) != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required")


def _fail(exc: svc.StorageError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.get("/apps/{name}", response_model=schemas.AppVolumesResponse)
def get_app_volumes(name: str, request: Request, db: Session = Depends(get_db)):
    _require_admin(request)
    try:
        return svc.list_app_volumes(db, name)
    except svc.StorageError as exc:
        raise _fail(exc)


@router.get("/unused", response_model=schemas.UnusedVolumesResponse)
def get_unused_volumes(request: Request, db: Session = Depends(get_db)):
    _require_admin(request)
    try:
        return {"volumes": svc.list_unused_volumes(db)}
    except svc.StorageError as exc:
        raise _fail(exc)


@router.delete("/pvcs/{namespace}/{name}", response_model=schemas.SuccessMessage)
def delete_volume(namespace: str, name: str, request: Request, db: Session = Depends(get_db)):
    _require_admin(request)
    try:
        svc.delete_volume(db, namespace, name)
    except svc.StorageError as exc:
        raise _fail(exc)
    return schemas.SuccessMessage(success=True, message=f"Volume {namespace}/{name} deleted")
