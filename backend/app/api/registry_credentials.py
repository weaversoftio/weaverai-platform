"""
CRUD for registry pull credentials and sync to cluster namespaces.
"""
import logging
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import schemas
from app.database import get_db
from app.services.cluster_service import get_current_cluster_info
from app.services import registry_credentials_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/registry-credentials", tags=["registry-credentials"])


@router.get("", response_model=List[schemas.RegistryCredentialResponse])
def list_registry_credentials(db: Session = Depends(get_db)):
    return registry_credentials_service.list_credentials(db)


@router.post("", response_model=schemas.RegistryCredentialResponse)
def create_registry_credential(
    body: schemas.RegistryCredentialCreate,
    db: Session = Depends(get_db),
):
    try:
        return registry_credentials_service.create_credential(
            db,
            name=body.name,
            registry_host=body.registry_host,
            username=body.username,
            password=body.password,
            tls_verify=body.tls_verify,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/{credential_id}")
def delete_registry_credential(credential_id: int, db: Session = Depends(get_db)):
    if not registry_credentials_service.delete_credential(db, credential_id):
        raise HTTPException(status_code=404, detail="Credential not found")
    return {"success": True}


@router.post("/{credential_id}/sync")
def sync_registry_credential(
    credential_id: int,
    body: schemas.RegistrySyncRequest,
    db: Session = Depends(get_db),
):
    cluster = get_current_cluster_info(db)
    if not cluster:
        raise HTTPException(status_code=404, detail="No cluster connected")
    try:
        return registry_credentials_service.sync_stored_credential(
            db,
            credential_id,
            cluster["api_url"],
            cluster["token"],
            body.namespaces,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception("Registry sync failed")
        raise HTTPException(status_code=500, detail=str(e))
