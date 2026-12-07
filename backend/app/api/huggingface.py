import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app import schemas
from app.database import get_db
from app.services import cluster_service
from app.services import huggingface_service as hf_svc

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/huggingface", tags=["huggingface"])


def _creds(db):
    cluster_info = cluster_service.get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")
    return cluster_info["api_url"], cluster_info["token"]


class EnsurePvcRequest(BaseModel):
    """Legacy name: ensures inference namespace only. PVC fields ignored."""

    namespace: str = Field(default="inference")

    class Config:
        extra = "ignore"


class DownloadRequest(BaseModel):
    repo_id: str = Field(..., min_length=1)
    revision: Optional[str] = None
    namespace: str = Field(default="inference")
    hf_token: Optional[str] = None
    storage_size: str = Field(default="50Gi", description="PVC size for this model download")
    storage_class_name: Optional[str] = Field(
        default=None,
        description="Optional StorageClass; defaults to WEAVERAI_SHARED_MODELS_STORAGE_CLASS or cluster default",
    )

    class Config:
        extra = "ignore"


@router.post("/ensure-pvc")
def ensure_pvc(body: EnsurePvcRequest, db=Depends(get_db)):
    api_url, token = _creds(db)
    ok, msg = hf_svc.ensure_inference_namespace(
        namespace=body.namespace,
        cluster_api_url=api_url,
        cluster_token=token,
    )
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {
        "success": True,
        "message": msg,
    }


@router.post("/download")
def start_download(body: DownloadRequest, db=Depends(get_db)):
    api_url, token = _creds(db)
    ok_ensure, msg_ensure = hf_svc.ensure_inference_namespace(
        namespace=body.namespace,
        cluster_api_url=api_url,
        cluster_token=token,
    )
    if not ok_ensure:
        raise HTTPException(status_code=400, detail=msg_ensure)
    ok, msg, job_name = hf_svc.start_hf_download_job(
        repo_id=body.repo_id,
        revision=body.revision,
        namespace=body.namespace,
        cluster_api_url=api_url,
        cluster_token=token,
        storage_size=body.storage_size,
        storage_class_name=body.storage_class_name,
        hf_token=body.hf_token,
    )
    if not ok or not job_name:
        raise HTTPException(status_code=400, detail=msg)
    return {
        "success": True,
        "message": msg,
        "job_name": job_name,
        "local_dir": hf_svc.hf_local_dir_for_repo(body.repo_id),
        "pvc_name": hf_svc.pvc_name_for_hf_repo(body.repo_id),
    }


@router.get("/jobs")
def list_jobs(namespace: str = Query("inference"), db=Depends(get_db)):
    api_url, token = _creds(db)
    ok, data = hf_svc.list_hf_download_jobs(namespace, api_url, token)
    if not ok:
        raise HTTPException(status_code=400, detail=str(data))
    return data


@router.get("/jobs/{job_name}/logs")
def job_logs(job_name: str, namespace: str = Query("inference"), tail_lines: int = Query(500), db=Depends(get_db)):
    api_url, token = _creds(db)
    ok, out = hf_svc.get_job_logs(job_name, namespace, api_url, token, tail_lines=tail_lines)
    if not ok:
        raise HTTPException(status_code=400, detail=out)
    return {"logs": out}


@router.delete("/jobs/{job_name}", response_model=schemas.SuccessMessage)
def delete_job(job_name: str, namespace: str = Query("inference"), db=Depends(get_db)):
    api_url, token = _creds(db)
    ok, msg = hf_svc.delete_hf_download_job(job_name, namespace, api_url, token)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"success": True, "message": msg}


@router.post("/jobs/{job_name}/stop", response_model=schemas.SuccessMessage)
def stop_job(job_name: str, namespace: str = Query("inference"), db=Depends(get_db)):
    api_url, token = _creds(db)
    ok, msg = hf_svc.stop_hf_download_job(job_name, namespace, api_url, token)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"success": True, "message": msg}


@router.delete("/pvcs/{pvc_name}", response_model=schemas.SuccessMessage)
def delete_pvc(pvc_name: str, namespace: str = Query("inference"), db=Depends(get_db)):
    api_url, token = _creds(db)
    ok, msg = hf_svc.delete_hf_model_pvc(pvc_name, namespace, api_url, token)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"success": True, "message": msg}


@router.get("/models")
def list_models(
    namespace: str = Query("inference"),
    refresh: bool = Query(
        False,
        description="If true, run per-PVC index Jobs (slower; bounded by WEAVERAI_HF_INDEX_MAX_SECONDS). "
        "If false, returns PVC list immediately with last cached file list.",
    ),
    db=Depends(get_db),
):
    api_url, token = _creds(db)
    ok_ensure, _ = hf_svc.ensure_inference_namespace(
        namespace=namespace,
        cluster_api_url=api_url,
        cluster_token=token,
    )
    if not ok_ensure:
        return {"items": [], "pvcs": [], "error": "Inference namespace not available"}
    ok, data = hf_svc.run_model_discovery(
        namespace, api_url, token, index_files=refresh
    )
    if not ok:
        raise HTTPException(status_code=400, detail=str(data))
    return data
