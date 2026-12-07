from fastapi import APIRouter
from typing import List

from app import schemas
from app.services import component_service

router = APIRouter(prefix="/api/catalog", tags=["catalog"])


@router.get("/categories", response_model=List[schemas.ComponentCategoryEntry])
def list_component_categories():
    return component_service.list_component_categories_metadata()
