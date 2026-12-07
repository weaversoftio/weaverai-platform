"""Scaffolding endpoint for dev-mcp's project_create — writes the one-time catalog
entry (pipeline.yaml/values.yaml/httproute.yaml/category.yaml) an agent-published app
needs before CI's first `POST /api/components/{name}/install` call can succeed.

Admin-only: not added to main.py's viewer_allowed_prefixes.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import models
from app.database import get_db
from app.services import app_catalog

router = APIRouter(prefix="/api/dev-apps", tags=["dev-apps"])


class ScaffoldRequest(BaseModel):
    name: str
    category: str = app_catalog.DEFAULT_CATEGORY
    port: int = 8080
    image_repository: str | None = None
    hostname: str | None = None


class ScaffoldResponse(BaseModel):
    name: str
    category: str
    entry_dir: str
    httproute_hostname: str
    image_repository: str


@router.post("/scaffold", response_model=ScaffoldResponse)
def scaffold(req: ScaffoldRequest, db: Session = Depends(get_db)) -> ScaffoldResponse:
    cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()  # noqa: E712
    registry_host = cluster.default_image_registry if cluster else None

    try:
        entry_dir = app_catalog.write_catalog_entry(
            req.name,
            category=req.category,
            port=req.port,
            image_repository=req.image_repository,
            hostname=req.hostname,
            registry_host=registry_host,
        )
        pipeline = app_catalog.read_pipeline(req.name, category=req.category)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except FileNotFoundError as e:
        raise HTTPException(status_code=503, detail=f"dev-apps catalog not ready: {e}")

    v = pipeline["vars"]
    return ScaffoldResponse(
        name=req.name,
        category=req.category,
        entry_dir=str(entry_dir),
        httproute_hostname=v["HTTPROUTE_HOSTNAME"]["default"],
        image_repository=v["IMAGE_REPOSITORY"]["default"],
    )
