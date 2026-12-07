import logging
import os
import tempfile
import threading

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app import schemas
from app.config import settings
from app.database import get_db
from app.services import cluster_service
from app.services import model_import_operations as ops_svc
from app.services import model_upload_service as upload_svc

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/model-uploads", tags=["model-uploads"])


def _creds(db: Session):
    cluster_info = cluster_service.get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")
    return cluster_info["api_url"], cluster_info["token"]


@router.get("/capabilities", response_model=schemas.ModelUploadCapabilitiesResponse)
def get_capabilities(db: Session = Depends(get_db)):
    api_url, token = _creds(db)
    return upload_svc.s3_capabilities(db, api_url, token)


@router.post("/presign", response_model=schemas.ModelUploadPresignResponse)
def presign_upload(
    request: Request,
    body: schemas.ModelUploadPresignRequest,
    db: Session = Depends(get_db),
):
    api_url, token = _creds(db)
    actor = None
    raw_user = getattr(getattr(request, "state", None), "user", None)
    if isinstance(raw_user, dict):
        actor = raw_user.get("username") or raw_user.get("email")
    try:
        result = upload_svc.presign_upload(
            db,
            api_url,
            token,
            filename=body.filename,
            size_bytes=body.size_bytes,
            target_id=body.target_id,
            destination=body.destination,
            gallery_model_name=body.gallery_model_name,
            target_node=body.target_node,
            created_by=actor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return result


@router.post("/complete-multipart", response_model=schemas.SuccessMessage)
def complete_multipart(
    body: schemas.ModelUploadCompleteMultipartRequest,
    db: Session = Depends(get_db),
):
    api_url, token = _creds(db)
    ok, msg = upload_svc.complete_multipart(
        db,
        api_url,
        token,
        target_id=body.target_id,
        bucket=body.bucket,
        object_key=body.object_key,
        upload_id=body.upload_id,
        parts=[p.model_dump() for p in body.parts],
        destination=body.destination,
    )
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"success": True, "message": msg}


@router.post("/abort-multipart", response_model=schemas.SuccessMessage)
def abort_multipart(
    body: schemas.ModelUploadAbortMultipartRequest,
    db: Session = Depends(get_db),
):
    api_url, token = _creds(db)
    ok, msg = upload_svc.abort_multipart(
        db,
        api_url,
        token,
        target_id=body.target_id,
        bucket=body.bucket,
        object_key=body.object_key,
        upload_id=body.upload_id,
        destination=body.destination,
    )
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"success": True, "message": msg}


@router.post("/import", response_model=schemas.ModelImportResponse)
def start_import(
    body: schemas.ModelImportRequest,
    db: Session = Depends(get_db),
):
    api_url, token = _creds(db)
    # Gallery ephemeral path: API deletes after Job success; force Job not to.
    delete_source = body.delete_source_after_import
    if body.destination_kind == "gallery":
        delete_source = False
    ok, msg, job_name, dest_info = upload_svc.start_import_job(
        db,
        api_url,
        token,
        bucket=body.bucket,
        object_key=body.object_key,
        target_id=body.target_id,
        name=body.name,
        namespace=body.namespace,
        destination_kind=body.destination_kind,
        storage_size=body.storage_size,
        storage_class_name=body.storage_class_name,
        target_node=body.target_node,
        delete_source_after_import=delete_source,
        chown_uid=body.chown_uid,
        chown_gid=body.chown_gid,
        operation_id=body.operation_id,
    )
    if not ok or not job_name:
        raise HTTPException(status_code=400, detail=msg)
    destination_path = dest_info.get("mount_path") or dest_info.get("host_path") or ""
    return {
        "success": True,
        "message": msg,
        "job_name": job_name,
        "destination_path": destination_path,
        "pvc_name": dest_info.get("pvc_name"),
        "operation_id": body.operation_id,
        "status": "running" if body.destination_kind == "gallery" else None,
        "model_name": body.name if body.destination_kind == "gallery" else None,
    }


@router.post(
    "/import-archive",
    response_model=schemas.ModelImportResponse,
    status_code=202,
)
async def import_gallery_archive(
    request: Request,
    file: UploadFile = File(...),
    name: str = Form(...),
    target_node: str = Form(...),
    namespace: str = Form("inference"),
    db: Session = Depends(get_db),
):
    """Accept a gallery archive and start the node import Job asynchronously.

    The multipart body is received here, then a Kubernetes Job is created and
    this handler returns **202** immediately. Streaming the archive into the
    Job pod and extract/verify continue in a background thread; progress is
    tracked via ``GET /api/model-uploads/operations`` so NGINX does not need to
    hold the request open through extract.
    """
    if not settings.model_upload_direct_archive_enabled:
        raise HTTPException(status_code=403, detail="Direct archive upload is disabled")

    filename = (file.filename or "").strip()
    if not filename:
        raise HTTPException(status_code=400, detail="filename is required")

    api_url, token = _creds(db)
    actor = None
    user = getattr(request, "state", None)
    raw_user = getattr(user, "user", None) if user is not None else None
    if isinstance(raw_user, dict):
        actor = raw_user.get("username") or raw_user.get("email")
    operation = ops_svc.create_operation(
        db,
        target_node=target_node,
        gallery_model_name=name,
        filename=filename,
        namespace=namespace,
        created_by=actor,
        phase="uploading",
        status="running",
    )
    temp_path = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix="-gallery-upload") as tmp:
            temp_path = tmp.name
            total = 0
            max_bytes = settings.model_upload_direct_archive_max_bytes
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Archive exceeds direct upload limit ({max_bytes} bytes)",
                    )
                tmp.write(chunk)

        ops_svc.update_operation(db, operation.id, size_bytes=total)
        ok, msg, job_name, dest_info = upload_svc.start_gallery_direct_archive_import(
            local_archive_path=temp_path,
            filename=filename,
            name=name,
            namespace=namespace,
            target_node=target_node,
            api_url=api_url,
            token=token,
            db=db,
            operation_id=operation.id,
            wait_for_completion=False,
        )
    except HTTPException:
        ops_svc.finalize_operation(
            db, operation.id, status="failed", error="upload rejected",
        )
        if temp_path and os.path.exists(temp_path):
            try:
                os.unlink(temp_path)
            except OSError:
                pass
        raise
    except Exception as exc:
        ops_svc.finalize_operation(
            db, operation.id, status="failed",
            error="upload interrupted" if "cancel" in str(exc).lower() else str(exc),
        )
        if temp_path and os.path.exists(temp_path):
            try:
                os.unlink(temp_path)
            except OSError:
                pass
        raise

    if not ok or not job_name:
        if temp_path and os.path.exists(temp_path):
            try:
                os.unlink(temp_path)
            except OSError:
                pass
        raise HTTPException(status_code=400, detail=msg)

    archive_in_pod = dest_info.get("archive_in_pod") or "/staging/incoming.archive"
    final_dir = dest_info.get("host_path") or ""
    size_bytes = int(dest_info.get("size_bytes") or total or 0)
    retained_path = temp_path
    threading.Thread(
        target=upload_svc.continue_gallery_direct_archive_import,
        kwargs={
            "local_archive_path": retained_path,
            "job_name": job_name,
            "namespace": namespace,
            "api_url": api_url,
            "token": token,
            "size_bytes": size_bytes,
            "archive_in_pod": archive_in_pod,
            "final_dir": final_dir,
            "operation_id": operation.id,
            "delete_local_archive": True,
        },
        daemon=True,
        name=f"gallery-import-{operation.id}",
    ).start()

    destination_path = final_dir
    body = schemas.ModelImportResponse(
        success=True,
        message=msg,
        job_name=job_name,
        destination_path=destination_path,
        pvc_name=None,
        operation_id=operation.id,
        status="running",
        model_name=name,
    )
    return JSONResponse(status_code=202, content=body.model_dump())


@router.get("/jobs")
def list_jobs(namespace: str = Query("inference"), db: Session = Depends(get_db)):
    api_url, token = _creds(db)
    ok, data = upload_svc.list_import_jobs(namespace, api_url, token)
    if not ok:
        raise HTTPException(status_code=400, detail=str(data))
    jobs = data.get("jobs", []) if isinstance(data, dict) else []
    for job in jobs:
        job["destination_path"] = job.pop("dest_dir", "") or ""
    return {"jobs": jobs}


@router.get("/jobs/{job_name}/logs")
def job_logs(
    job_name: str,
    namespace: str = Query("inference"),
    tail_lines: int = Query(500, ge=1, le=10000),
    db: Session = Depends(get_db),
):
    from app.services.inference_service import _is_valid_k8s_name

    if not _is_valid_k8s_name(job_name) or not _is_valid_k8s_name(namespace):
        raise HTTPException(status_code=400, detail="Invalid job_name or namespace")
    api_url, token = _creds(db)
    ok, out = upload_svc.get_import_job_logs(job_name, namespace, api_url, token, tail_lines=tail_lines)
    if not ok:
        raise HTTPException(status_code=400, detail=out)
    return {"logs": out}


@router.post("/jobs/{job_name}/stop", response_model=schemas.SuccessMessage)
def stop_job(
    job_name: str,
    namespace: str = Query("inference"),
    db: Session = Depends(get_db),
):
    api_url, token = _creds(db)
    ok, msg = upload_svc.stop_import_job(job_name, namespace, api_url, token)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"success": True, "message": msg}


@router.delete("/jobs/{job_name}", response_model=schemas.SuccessMessage)
def delete_job(
    job_name: str,
    namespace: str = Query("inference"),
    db: Session = Depends(get_db),
):
    api_url, token = _creds(db)
    ok, msg = upload_svc.delete_import_job(job_name, namespace, api_url, token)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"success": True, "message": msg}


@router.delete("/pvcs/{pvc_name}", response_model=schemas.SuccessMessage)
def delete_pvc(
    pvc_name: str,
    namespace: str = Query("inference"),
    db: Session = Depends(get_db),
):
    api_url, token = _creds(db)
    ok, msg = upload_svc.delete_upload_pvc(pvc_name, namespace, api_url, token)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"success": True, "message": msg}


@router.get("/operations", response_model=schemas.ModelImportOperationListResponse)
def list_operations(db: Session = Depends(get_db)):
    try:
        api_url, token = _creds(db)
        upload_svc.sync_live_operations_from_jobs(db, api_url, token)
    except HTTPException:
        pass
    except Exception:
        logger.exception("Could not sync import operations from Jobs")
    return {"operations": ops_svc.list_live(db)}


@router.get("/operations/history", response_model=schemas.ModelImportOperationListResponse)
def list_operation_history(db: Session = Depends(get_db)):
    return {"operations": ops_svc.list_history(db)}


@router.post(
    "/operations/{operation_id}/progress",
    response_model=schemas.ModelImportOperationResponse,
)
def report_operation_progress(
    operation_id: int,
    body: schemas.ModelImportProgressUpdate,
    db: Session = Depends(get_db),
):
    """Best-effort browser upload progress so Gallery imports can show % after
    leaving the upload page. Only applies while phase is still ``uploading``."""
    try:
        return ops_svc.report_upload_progress(
            db, operation_id, progress_percent=body.progress_percent,
        )
    except ops_svc.OperationNotFound:
        raise HTTPException(status_code=404, detail="Operation not found")
    except ops_svc.OperationConflict as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/operations/{operation_id}/cancel", response_model=schemas.ModelImportOperationResponse)
def cancel_operation(operation_id: int, db: Session = Depends(get_db)):
    api_url, token = _creds(db)
    try:
        row = ops_svc.get_operation(db, operation_id)
        result = ops_svc.cancel_operation(
            db, operation_id, cluster_api_url=api_url, cluster_token=token,
        )
        upload_svc.maybe_delete_operation_object(db, row)
        return result
    except ops_svc.OperationNotFound:
        raise HTTPException(status_code=404, detail="Operation not found")
    except ops_svc.OperationConflict as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/operations/{operation_id}/retry", response_model=schemas.ModelImportRetryResponse)
def retry_operation(operation_id: int, db: Session = Depends(get_db)):
    try:
        row = ops_svc.get_operation(db, operation_id)
        upload_svc.maybe_delete_operation_object(db, row)
        row, node, model_name = ops_svc.retry_operation(db, operation_id)
    except ops_svc.OperationNotFound:
        raise HTTPException(status_code=404, detail="Operation not found")
    except ops_svc.OperationConflict as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {
        "needs_reupload": True,
        "target_node": node,
        "gallery_model_name": model_name,
        "operation_id": row.id,
    }


@router.post("/operations/{operation_id}/dismiss", response_model=schemas.ModelImportOperationResponse)
def dismiss_operation(operation_id: int, db: Session = Depends(get_db)):
    try:
        row = ops_svc.get_operation(db, operation_id)
        upload_svc.maybe_delete_operation_object(db, row)
        return ops_svc.dismiss_operation(db, operation_id)
    except ops_svc.OperationNotFound:
        raise HTTPException(status_code=404, detail="Operation not found")
    except ops_svc.OperationConflict as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/operations/history", response_model=schemas.SuccessMessage)
def clear_operation_history(db: Session = Depends(get_db)):
    count = ops_svc.clear_history(db)
    return {"success": True, "message": f"Cleared {count} finished operations"}
