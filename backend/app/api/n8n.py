"""n8n workflow/execution control API.

Instance settings sub-routes mirror `skills.py`'s Open WebUI instance-settings
shape (upsert-by-name, never returns the raw/encrypted key). Workflow/execution
sub-routes are thin pass-through wrappers around `n8n_service.py` -- n8n's
workflow JSON shape is large and version-dependent, so (matching
`gpu_operator.py`/`cluster_monitoring.py`'s precedent for pass-through JSON)
these return raw dicts rather than hand-modeling n8n's full schema.

Error mapping mirrors `skills.py`'s existing Open WebUI bridge convention:
`N8nNotInstalled` -> 409, `N8nBridgeAuthError` -> 400 if no key is configured
yet else 502 (a configured-but-rejected key is n8n's problem, not ours),
anything else `N8nBridgeError`/`N8nBridgeUnavailable` -> 502.
"""
from __future__ import annotations

import logging
from typing import List, NoReturn, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app import models, schemas
from app.database import get_db
from app.services import n8n_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/n8n", tags=["n8n"])


def _instance_out(inst: models.N8nInstance) -> schemas.N8nInstanceOut:
    return schemas.N8nInstanceOut(
        id=inst.id,
        name=inst.name,
        base_url=inst.base_url,
        namespace=inst.namespace,
        has_api_key=bool(inst.api_key_encrypted),
        last_error=inst.last_error,
        created_at=inst.created_at,
    )


def _get_instance(db: Session, instance_id: int) -> models.N8nInstance:
    inst = db.query(models.N8nInstance).filter(models.N8nInstance.id == instance_id).first()
    if inst is None:
        raise HTTPException(status_code=404, detail="no such n8n instance")
    return inst


def _handle_bridge_error(exc: n8n_service.N8nBridgeError, inst: models.N8nInstance) -> NoReturn:
    if isinstance(exc, n8n_service.N8nNotInstalled):
        raise HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, n8n_service.N8nBridgeAuthError):
        raise HTTPException(status_code=502 if inst.api_key_encrypted else 400, detail=str(exc))
    raise HTTPException(status_code=502, detail=str(exc))


# --- instances ---------------------------------------------------------------

@router.get("/instances", response_model=List[schemas.N8nInstanceOut])
def list_instances(db: Session = Depends(get_db)) -> List[schemas.N8nInstanceOut]:
    return [
        _instance_out(inst)
        for inst in db.query(models.N8nInstance).order_by(models.N8nInstance.id).all()
    ]


@router.post("/instances", response_model=schemas.N8nInstanceOut)
def upsert_instance(
    req: schemas.N8nInstanceCreate, db: Session = Depends(get_db)
) -> schemas.N8nInstanceOut:
    inst = db.query(models.N8nInstance).filter(models.N8nInstance.name == req.name).first()
    if inst is None:
        inst = models.N8nInstance(name=req.name)
        db.add(inst)

    if req.base_url is not None:
        inst.base_url = req.base_url.rstrip("/") or None
    if req.namespace is not None:
        inst.namespace = req.namespace or None
    if req.api_key:
        try:
            inst.api_key_encrypted = n8n_service.encrypt_api_key(req.api_key)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    db.commit()
    db.refresh(inst)
    return _instance_out(inst)


# --- workflows -----------------------------------------------------------------

@router.get("/instances/{instance_id}/workflows")
def list_workflows(
    instance_id: int,
    active: Optional[bool] = Query(default=None),
    tags: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    inst = _get_instance(db, instance_id)
    try:
        return {"data": n8n_service.list_workflows(db, inst, active=active, tags=tags)}
    except n8n_service.N8nBridgeError as exc:
        _handle_bridge_error(exc, inst)


@router.post("/instances/{instance_id}/workflows")
def create_workflow(instance_id: int, payload: dict, db: Session = Depends(get_db)):
    inst = _get_instance(db, instance_id)
    try:
        return n8n_service.create_workflow(db, inst, payload)
    except n8n_service.N8nBridgeError as exc:
        _handle_bridge_error(exc, inst)


@router.get("/instances/{instance_id}/workflows/{workflow_id}")
def get_workflow(instance_id: int, workflow_id: str, db: Session = Depends(get_db)):
    inst = _get_instance(db, instance_id)
    try:
        result = n8n_service.get_workflow(db, inst, workflow_id)
    except n8n_service.N8nBridgeError as exc:
        _handle_bridge_error(exc, inst)
    if result is None:
        raise HTTPException(status_code=404, detail=f"no such workflow: {workflow_id}")
    return result


@router.put("/instances/{instance_id}/workflows/{workflow_id}")
def update_workflow(instance_id: int, workflow_id: str, payload: dict, db: Session = Depends(get_db)):
    inst = _get_instance(db, instance_id)
    try:
        return n8n_service.update_workflow(db, inst, workflow_id, payload)
    except n8n_service.N8nBridgeError as exc:
        _handle_bridge_error(exc, inst)


@router.delete("/instances/{instance_id}/workflows/{workflow_id}")
def delete_workflow(instance_id: int, workflow_id: str, db: Session = Depends(get_db)):
    inst = _get_instance(db, instance_id)
    try:
        return n8n_service.delete_workflow(db, inst, workflow_id)
    except n8n_service.N8nBridgeError as exc:
        _handle_bridge_error(exc, inst)


@router.post("/instances/{instance_id}/workflows/{workflow_id}/activate")
def activate_workflow(instance_id: int, workflow_id: str, db: Session = Depends(get_db)):
    inst = _get_instance(db, instance_id)
    try:
        return n8n_service.activate_workflow(db, inst, workflow_id)
    except n8n_service.N8nBridgeError as exc:
        _handle_bridge_error(exc, inst)


@router.post("/instances/{instance_id}/workflows/{workflow_id}/deactivate")
def deactivate_workflow(instance_id: int, workflow_id: str, db: Session = Depends(get_db)):
    inst = _get_instance(db, instance_id)
    try:
        return n8n_service.deactivate_workflow(db, inst, workflow_id)
    except n8n_service.N8nBridgeError as exc:
        _handle_bridge_error(exc, inst)


# --- executions ----------------------------------------------------------------

@router.get("/instances/{instance_id}/executions")
def list_executions(
    instance_id: int,
    workflow_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    inst = _get_instance(db, instance_id)
    try:
        return {"data": n8n_service.list_executions(db, inst, workflow_id=workflow_id)}
    except n8n_service.N8nBridgeError as exc:
        _handle_bridge_error(exc, inst)


@router.get("/instances/{instance_id}/executions/{execution_id}")
def get_execution(instance_id: int, execution_id: str, db: Session = Depends(get_db)):
    inst = _get_instance(db, instance_id)
    try:
        result = n8n_service.get_execution(db, inst, execution_id)
    except n8n_service.N8nBridgeError as exc:
        _handle_bridge_error(exc, inst)
    if result is None:
        raise HTTPException(status_code=404, detail=f"no such execution: {execution_id}")
    return result


@router.delete("/instances/{instance_id}/executions/{execution_id}")
def delete_execution(instance_id: int, execution_id: str, db: Session = Depends(get_db)):
    inst = _get_instance(db, instance_id)
    try:
        return n8n_service.delete_execution(db, inst, execution_id)
    except n8n_service.N8nBridgeError as exc:
        _handle_bridge_error(exc, inst)
