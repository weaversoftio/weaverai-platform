"""
API routes for NVIDIA GPU Operator management.
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel, field_validator, Field
from typing import Optional, Dict, List
from app.database import get_db
from app import models
from app.services import gpu_operator_service
import logging

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/gpu-operator", tags=["gpu-operator"])


class InstallRequest(BaseModel):
    variables: Optional[Dict[str, str]] = None


class PerNodeMigOverride(BaseModel):
    node_selector: str
    mig_profile: str
    mig_devices: Optional[Dict[str, int]] = None

    @field_validator("node_selector", "mig_profile")
    @classmethod
    def non_empty_string(cls, value: str) -> str:
        value = (value or "").strip()
        if not value:
            raise ValueError("must not be empty")
        return value

    @field_validator("mig_devices")
    @classmethod
    def validate_mig_devices(cls, value: Optional[Dict[str, int]]) -> Optional[Dict[str, int]]:
        if value is None:
            return value
        for key, count in value.items():
            if not str(key).strip():
                raise ValueError("mig_devices keys must not be empty")
            if not isinstance(count, int) or count <= 0:
                raise ValueError("mig_devices counts must be positive integers")
        return value


class GPUOperatorConfigRequest(BaseModel):
    mig_manager_enabled: bool = True
    mig_strategy: str = "single"
    per_node_overrides: List[PerNodeMigOverride] = Field(default_factory=list)

    @field_validator("mig_strategy")
    @classmethod
    def validate_strategy(cls, value: str) -> str:
        strategy = (value or "").strip().lower()
        if strategy not in {"single", "mixed"}:
            raise ValueError("mig_strategy must be 'single' or 'mixed'")
        return strategy


@router.get("/status")
def get_status(db: Session = Depends(get_db)):
    """Get NVIDIA GPU Operator status from the cluster (not database)."""
    try:
        return gpu_operator_service.get_gpu_operator_status(db)
    except Exception as e:
        logger.error(f"Error fetching GPU Operator status: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching GPU Operator status: {str(e)}",
        )


@router.get("/resources")
def get_resources(db: Session = Depends(get_db)):
    """Get available GPU resources from cluster nodes (allocatable)."""
    try:
        return gpu_operator_service.get_available_gpu_resources(db)
    except Exception as e:
        logger.error(f"Error fetching GPU resources: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching GPU resources: {str(e)}",
        )


@router.get("/mig/capabilities")
def get_mig_capabilities(db: Session = Depends(get_db)):
    """Get detected MIG profile capabilities per node."""
    try:
        return gpu_operator_service.get_gpu_mig_capabilities(db)
    except Exception as e:
        logger.error(f"Error fetching MIG capabilities: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching MIG capabilities: {str(e)}",
        )


@router.post("/install")
def install(request: Optional[InstallRequest] = None, db: Session = Depends(get_db)):
    """Install the NVIDIA GPU Operator via Helm."""
    try:
        variables = request.variables if request else None
        result = gpu_operator_service.install_gpu_operator(db, variables)
        if not result["success"]:
            raise HTTPException(status_code=400, detail=result["message"])
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error installing GPU Operator: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error installing GPU Operator: {str(e)}",
        )


@router.post("/uninstall")
def uninstall(db: Session = Depends(get_db)):
    """Uninstall the NVIDIA GPU Operator via Helm."""
    try:
        result = gpu_operator_service.uninstall_gpu_operator(db)
        if not result["success"]:
            raise HTTPException(status_code=400, detail=result["message"])
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error uninstalling GPU Operator: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error uninstalling GPU Operator: {str(e)}",
        )


@router.get("/config")
def get_config(db: Session = Depends(get_db)):
    """Get persisted GPU Operator MIG configuration."""
    try:
        return gpu_operator_service.get_gpu_operator_config(db)
    except Exception as e:
        logger.error(f"Error fetching GPU Operator config: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching GPU Operator config: {str(e)}",
        )


@router.put("/config")
def update_config(request: GPUOperatorConfigRequest, db: Session = Depends(get_db)):
    """Save GPU Operator MIG configuration without applying it."""
    try:
        payload = {
            "mig_manager_enabled": request.mig_manager_enabled,
            "mig_strategy": request.mig_strategy,
            "per_node_overrides": [item.model_dump() for item in request.per_node_overrides],
        }
        return gpu_operator_service.update_gpu_operator_config(db, payload)
    except Exception as e:
        logger.error(f"Error updating GPU Operator config: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error updating GPU Operator config: {str(e)}",
        )


@router.post("/apply")
def apply_config(db: Session = Depends(get_db)):
    """Apply saved GPU Operator MIG configuration via helm upgrade --install."""
    try:
        result = gpu_operator_service.apply_gpu_operator_config(db)
        if not result["success"]:
            raise HTTPException(status_code=400, detail=result["message"])
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error applying GPU Operator config: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error applying GPU Operator config: {str(e)}",
        )


@router.get("/values")
def get_values():
    """Get GPU Operator values.yaml content."""
    try:
        return gpu_operator_service.get_gpu_operator_values_yaml()
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Error fetching GPU Operator values.yaml: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error fetching values.yaml: {str(e)}")


class GPUOperatorValuesRequest(BaseModel):
    values_yaml: str


@router.put("/values")
def update_values(request: GPUOperatorValuesRequest):
    """Update GPU Operator values.yaml content."""
    try:
        return gpu_operator_service.update_gpu_operator_values_yaml(request.values_yaml)
    except Exception as e:
        logger.error(f"Error updating GPU Operator values.yaml: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error updating values.yaml: {str(e)}")


@router.get("/installation-logs")
def get_installation_logs(db: Session = Depends(get_db)):
    """Get combined install/uninstall logs for GPU Operator."""
    component = db.query(models.InfrastructureComponent).filter(
        models.InfrastructureComponent.name == "gpu-operator"
    ).first()
    if not component:
        return {"logs": "", "component_name": "gpu-operator"}

    all_logs = []
    if component.installation_logs:
        all_logs.append("=== INSTALLATION LOGS ===\n")
        all_logs.append(component.installation_logs)
    if component.uninstall_logs:
        all_logs.append("\n\n=== UNINSTALL LOGS ===\n")
        all_logs.append(component.uninstall_logs)

    return {"logs": "\n".join(all_logs), "component_name": "gpu-operator"}
