"""Admin-only API for connecting models to the platform's LiteLLM gateway.

Deliberately NOT in main.py's viewer_allowed_prefixes, so authz_middleware already
403s viewers; `require_admin` is kept per-route as defense in depth (same pattern
as app/api/assistant.py).
"""
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app import schemas
from app.database import get_db
from app.services import gateway_catalog, gateway_models_service as svc


def require_admin(request: Request) -> None:
    if getattr(request.state, "role", None) != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required")


router = APIRouter(prefix="/api/gateway/models", tags=["gateway-models"], dependencies=[Depends(require_admin)])


def _http(e: svc.GatewayError) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=e.detail)


@router.get("/catalog", response_model=schemas.GatewayCatalogResponse)
def get_catalog() -> schemas.GatewayCatalogResponse:
    return schemas.GatewayCatalogResponse.model_validate({"providers": gateway_catalog.build_catalog()})


@router.get("", response_model=schemas.GatewayModelEntriesResponse)
async def list_models(db: Session = Depends(get_db)) -> schemas.GatewayModelEntriesResponse:
    try:
        return schemas.GatewayModelEntriesResponse.model_validate({"models": await svc.list_entries(db)})
    except svc.GatewayError as e:
        raise _http(e) from e


@router.post("", response_model=schemas.GatewayModelCreated)
async def create_model(payload: schemas.GatewayModelCreate, db: Session = Depends(get_db)):
    try:
        return await svc.create_model(db, payload)
    except svc.GatewayError as e:
        raise _http(e) from e


@router.post("/test", response_model=schemas.GatewayTestResult)
async def test_model(payload: schemas.GatewayModelCreate, db: Session = Depends(get_db)):
    try:
        return await svc.check_connection(db, payload)
    except svc.GatewayError as e:
        raise _http(e) from e


@router.patch("/{model_id}", response_model=schemas.GatewayModelCreated)
async def update_model(model_id: str, payload: schemas.GatewayModelUpdate, db: Session = Depends(get_db)):
    try:
        return await svc.update_model(db, model_id, payload)
    except svc.GatewayError as e:
        raise _http(e) from e


@router.delete("/{model_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_model(model_id: str, db: Session = Depends(get_db)) -> Response:
    try:
        await svc.delete_model(db, model_id)
    except svc.GatewayError as e:
        raise _http(e) from e
    return Response(status_code=status.HTTP_204_NO_CONTENT)
