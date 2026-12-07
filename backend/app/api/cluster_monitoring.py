"""
API routes for cluster CPU/memory/disk/network monitoring: metrics-server /
kube-prometheus-stack install-status probing, and Prometheus-backed node/pod
usage queries.
"""
from typing import List, Optional
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.services import cluster_monitoring_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/cluster-monitoring", tags=["cluster-monitoring"])


@router.get("/status")
def get_status(db: Session = Depends(get_db)):
    """Install status of metrics-server and kube-prometheus-stack."""
    try:
        return {
            "metrics_server_installed": cluster_monitoring_service.is_metrics_server_installed(db),
            "prometheus_installed": cluster_monitoring_service.is_prometheus_installed(db),
        }
    except Exception as e:
        logger.error(f"Error fetching cluster monitoring status: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching cluster monitoring status: {str(e)}",
        )


@router.get("/nodes")
def get_nodes(db: Session = Depends(get_db)):
    """Per-node CPU/memory/disk/network usage, sourced from Prometheus."""
    try:
        return cluster_monitoring_service.get_node_usage(db)
    except Exception as e:
        logger.error(f"Error fetching node usage: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching node usage: {str(e)}",
        )


@router.get("/pods")
def get_pods(namespace: Optional[str] = None, db: Session = Depends(get_db)):
    """Per-pod CPU/memory usage, sourced from Prometheus. Optionally filter by namespace."""
    try:
        return cluster_monitoring_service.get_pod_usage(db, namespace=namespace)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error fetching pod usage: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching pod usage: {str(e)}",
        )


class PodSeries(BaseModel):
    pod: str
    cpu: List[List[float]] = []
    mem: List[List[float]] = []
    cpu_request: Optional[float] = None
    cpu_limit: Optional[float] = None
    mem_request: Optional[float] = None
    mem_limit: Optional[float] = None


class PodSeriesResponse(BaseModel):
    available: bool
    pods: List[PodSeries] = []


@router.get("/pods/{namespace}/series", response_model=PodSeriesResponse)
def get_pod_series(
    namespace: str,
    pods: str = "",
    minutes: int = 30,
    db: Session = Depends(get_db),
):
    """Per-pod CPU (cores) / memory (bytes) time series for the last `minutes`
    (clamped 5..180) with requests/limits. `pods` is comma-separated.
    Returns `{available: false, pods: []}` when Prometheus isn't installed."""
    minutes = max(5, min(180, minutes))
    step = f"{max(1, minutes * 60 // 60)}s"
    pod_list = [p.strip() for p in pods.split(",") if p.strip()]
    try:
        return cluster_monitoring_service.get_pod_series(db, namespace, pod_list, minutes, step)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error fetching pod series: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching pod series: {str(e)}",
        )
