from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session
from typing import List, Optional
import logging

from app import schemas, models
from app.database import get_db
from app.services import (
    inference_service,
    inference_monitoring_service,
    cluster_service,
    model_gallery_service,
    gpu_device_service,
    litellm_client,
)
from app.services.deployment_profiles import (
    committed_utilization_for_uuid,
    profiles_payload,
    recommend_profile,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/inference", tags=["inference"])


def _get_cluster_credentials(db: Session):
    """Helper to retrieve the connected cluster credentials."""
    cluster_info = cluster_service.get_current_cluster_info(db)
    if not cluster_info:
        raise HTTPException(status_code=400, detail="No cluster connected")
    return cluster_info["api_url"], cluster_info["token"]


@router.get("", response_model=List[schemas.InferenceDeployResponse])
def list_inference_deployments(db: Session = Depends(get_db)):
    """List platform-managed deployments plus labeled cluster Serving workloads."""
    return inference_service.list_deployments_for_api(db)


def _deploy_response(
    deployment: models.InferenceDeployment,
) -> schemas.InferenceDeployResponse:
    """Serialize a deploy row, attaching transient external_access_error if set."""
    resp = schemas.InferenceDeployResponse.model_validate(deployment)
    err = getattr(deployment, "_external_access_error", None)
    if err:
        resp = resp.model_copy(update={"external_access_error": err})
    return resp


@router.post("/deploy", response_model=schemas.InferenceDeployResponse)
def deploy_inference_model(
    request: schemas.InferenceDeployRequest,
    db: Session = Depends(get_db),
):
    """Deploy a new vLLM inference model."""
    api_url, token = _get_cluster_credentials(db)

    success, message, deployment = inference_service.deploy_model(
        db=db,
        request=request,
        cluster_api_url=api_url,
        cluster_token=token,
    )

    if not success:
        if deployment:
            # Return the deployment record even on failure so the frontend
            # can show the error state.
            return _deploy_response(deployment)
        raise HTTPException(status_code=400, detail=message)

    return _deploy_response(deployment)


@router.get("/model-sources/nodes", response_model=dict)
def get_inference_model_source_nodes(db: Session = Depends(get_db)):
    """Get node choices for local host-path model source."""
    api_url, token = _get_cluster_credentials(db)
    success, data_or_error = inference_service.get_model_source_nodes(
        db=db,
        cluster_api_url=api_url,
        cluster_token=token,
    )
    if not success:
        raise HTTPException(status_code=400, detail=data_or_error)
    return data_or_error


@router.get("/suggested-external-hostname", response_model=dict)
def get_suggested_external_hostname(
    name: str = Query(..., min_length=1),
    db: Session = Depends(get_db),
):
    """Suggest an HTTPRoute hostname for a new inference deployment."""
    api_url, token = _get_cluster_credentials(db)
    hostname = inference_service.resolve_external_hostname(
        name.strip(), api_url, token,
    )
    return {"hostname": hostname}


@router.get("/gateway-models", response_model=schemas.GatewayModelsResponse)
async def list_gateway_models(db: Session = Depends(get_db)):
    """Models registered on the platform's LiteLLM gateway (read-only, no secrets)."""
    entries = await litellm_client.list_models(db, gateway_only=True)
    if entries is None:
        raise HTTPException(status_code=502, detail="LiteLLM gateway is unavailable or not installed")
    out: List[schemas.GatewayModel] = []
    for e in entries:
        if not isinstance(e, dict) or not e.get("model_name"):
            continue
        params = e.get("litellm_params") or {}
        info = e.get("model_info") or {}
        backing = params.get("model")
        out.append(
            schemas.GatewayModel(
                model_name=str(e["model_name"]),
                provider=info.get("litellm_provider") or (backing.split("/", 1)[0] if isinstance(backing, str) and "/" in backing else None),
                backing_model=backing if isinstance(backing, str) else None,
                api_base=params.get("api_base") if isinstance(params.get("api_base"), str) else None,
                mode=info.get("mode") if isinstance(info.get("mode"), str) else None,
            )
        )
    return schemas.GatewayModelsResponse(models=out)


@router.get("/model-gallery", response_model=schemas.ModelGalleryResponse)
def get_model_gallery(
    node: Optional[str] = Query(None),
    include_gpu: bool = Query(True),
    db: Session = Depends(get_db),
):
    """List model weights staged under the gallery base path on a GPU node."""
    api_url, token = _get_cluster_credentials(db)
    ok, data = model_gallery_service.list_gallery_models(
        db=db,
        cluster_api_url=api_url,
        cluster_token=token,
        node=node,
        include_gpu=include_gpu,
    )
    if not ok:
        raise HTTPException(status_code=400, detail=str(data))
    return data


@router.get("/model-gallery/vllm-image", response_model=schemas.ModelGalleryVllmImageResponse)
def get_model_gallery_vllm_image(
    node: str = Query(..., min_length=1),
    gpu_count: int = Query(1, ge=0),
    db: Session = Depends(get_db),
):
    """Check whether the configured local vLLM image exists on a node."""
    api_url, token = _get_cluster_credentials(db)
    ok, data = model_gallery_service.check_vllm_image_on_node(
        api_url, token, node.strip(), gpu_count=gpu_count, db=db,
    )
    if not ok:
        raise HTTPException(status_code=400, detail="Failed to check vLLM image on node")
    return {
        "node": data.get("node", node),
        "image": data.get("image", ""),
        "present": bool(data.get("present")),
    }


@router.get(
    "/model-gallery/node-capacity",
    response_model=schemas.ModelGalleryNodeCapacityResponse,
)
def get_model_gallery_node_capacity(
    node: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    """GPU allocatable / allocated / free per node for gallery deploy planning."""
    api_url, token = _get_cluster_credentials(db)
    ok, data = inference_service.get_node_gpu_capacity(
        api_url, token, node=node.strip() if node else None,
    )
    if not ok:
        raise HTTPException(status_code=400, detail=str(data))
    return data


@router.get(
    "/deployment-profiles",
    response_model=schemas.DeploymentProfilesResponse,
)
def get_deployment_profiles(
    gallery_model_name: Optional[str] = Query(None),
    node: Optional[str] = Query(None),
    gpu_uuid: Optional[str] = Query(None),
    model_context: Optional[int] = Query(
        None, ge=1, description="Model max_position_embeddings from gallery metadata",
    ),
    weight_bytes: Optional[int] = Query(
        None, ge=0, description="Total weight size from gallery metadata",
    ),
    model_type: Optional[str] = Query(None, max_length=128),
    db: Session = Depends(get_db),
):
    """List gallery deploy profiles, with a recommendation for the selected model.

    Do not wait on node Jobs here. GPU inventory is a separate call; blocking
    this handler left the deploy form with an empty profile grid. The caller
    (Model Gallery deploy page) forwards the metadata it already has from the
    gallery listing so the recommendation and context clamping are real.
    """
    directory = (gallery_model_name or "").strip()
    target_node = (node or "").strip()
    gpu_free = None
    gpu_total = None
    committed = 0.0
    if target_node:
        rows = (
            db.query(models.InferenceDeployment)
            .filter(models.InferenceDeployment.target_node == target_node)
            .all()
        )
        committed = committed_utilization_for_uuid(rows, gpu_uuid)
    metadata: dict = {}
    if model_context:
        metadata["max_position_embeddings"] = model_context
    if weight_bytes:
        metadata["weight_bytes"] = weight_bytes
    if model_type:
        metadata["model_type"] = model_type.strip()
    recommended = recommend_profile(
        metadata or None,
        directory_name=directory,
        has_gpu=True,
    )
    return profiles_payload(
        recommended=recommended,
        gpu_free_mib=gpu_free,
        gpu_total_mib=gpu_total,
        committed_utilization=committed,
        metadata=metadata,
    )


@router.get("/gpu-devices", response_model=schemas.NodeGpuDevicesResponse)
def get_gpu_devices(
    node: str = Query(..., min_length=1),
    db: Session = Depends(get_db),
):
    """Physical GPU inventory on a node for pinning a gallery deployment."""
    api_url, token = _get_cluster_credentials(db)
    ok, data = gpu_device_service.list_node_gpu_devices(
        db, api_url, token, node.strip(),
    )
    if not ok:
        raise HTTPException(status_code=400, detail=str(data))
    return data


@router.delete(
    "/model-gallery/{directory_name}",
    response_model=schemas.ModelGalleryDeleteResponse,
)
def delete_model_gallery_entry(
    directory_name: str,
    node: str = Query(..., min_length=1),
    db: Session = Depends(get_db),
):
    """Delete staged gallery model weights from a node's hostPath gallery directory."""
    api_url, token = _get_cluster_credentials(db)
    ok, message, info = model_gallery_service.delete_gallery_model(
        db=db,
        cluster_api_url=api_url,
        cluster_token=token,
        directory_name=directory_name,
        node=node.strip(),
    )
    if not ok or not info:
        raise HTTPException(status_code=400, detail=message)
    return {
        "success": True,
        "message": message,
        "node": info["node"],
        "directory_name": info["directory_name"],
        "deleted_path": info["deleted_path"],
    }


@router.get("/monitoring", response_model=schemas.InferenceMonitoringSnapshot)
def get_inference_monitoring(db: Session = Depends(get_db)):
    """Live health and token-throughput snapshot for discovered inference models."""
    try:
        return inference_monitoring_service.get_monitoring_snapshot(db)
    except inference_monitoring_service.NoClusterConnected:
        raise HTTPException(status_code=400, detail="No cluster connected")
    except inference_monitoring_service.MonitoringCapabilityError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except Exception as exc:
        logger.error("Error building inference monitoring snapshot: %s", exc, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Error building inference monitoring snapshot",
        ) from exc


@router.get("/monitoring/summary", response_model=schemas.InferenceMonitoringSummary)
def get_inference_monitoring_summary(
    hours: int = Query(24, ge=1, le=168),
    db: Session = Depends(get_db),
):
    """Engine-level request totals over the look-back window (not an SLO)."""
    return inference_monitoring_service.monitoring_summary(db, hours=hours)


@router.get(
    "/monitoring/attention",
    response_model=schemas.InferenceMonitoringAttentionResponse,
)
def get_inference_monitoring_attention(db: Session = Depends(get_db)):
    return {"items": inference_monitoring_service.list_needs_attention(db)}


@router.get("/monitoring/rules", response_model=schemas.InferenceMonitoringRulesResponse)
def get_inference_monitoring_rules(db: Session = Depends(get_db)):
    """Alert rules for serving monitoring: catalog, mail address, per-model picks."""
    return inference_monitoring_service.list_monitoring_rules(db)


@router.put("/monitoring/rules", response_model=schemas.InferenceMonitoringRulesResponse)
def update_inference_monitoring_rules(
    body: schemas.InferenceMonitoringRulesUpdate,
    db: Session = Depends(get_db),
):
    """Save thresholds, which models are watched, and where to send mail.
    Admin-only: the RBAC middleware rejects non-GET from viewers first."""
    try:
        return inference_monitoring_service.save_monitoring_rules(
            db,
            body.rules,
            email=body.email,
            subscriptions=body.subscriptions,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get(
    "/monitoring/issues",
    response_model=schemas.InferenceMonitoringIssueListResponse,
)
def list_inference_monitoring_issues(
    include_acknowledged: bool = Query(False),
    db: Session = Depends(get_db),
):
    """Open and historical serving issues. Unacknowledged history is kept past retention."""
    return {"issues": inference_monitoring_service.list_performance_issues(
        db, include_acknowledged=include_acknowledged,
    )}


@router.post(
    "/monitoring/issues/{issue_id}/acknowledge",
    response_model=schemas.InferenceModelIssue,
)
def acknowledge_inference_monitoring_issue(
    issue_id: int,
    body: schemas.InferenceMonitoringAcknowledgeRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """Human-ack a serving alert so it can age out of the retained history."""
    user = getattr(request.state, "user", None)
    actor = None
    if isinstance(user, dict):
        actor = user.get("username") or user.get("email") or user.get("sub")
    elif user is not None:
        actor = getattr(user, "username", None) or str(user)
    try:
        return inference_monitoring_service.acknowledge_performance_issue(
            db, issue_id, actor=actor or "admin", note=body.note,
        )
    except inference_monitoring_service.IssueNotFound:
        raise HTTPException(status_code=404, detail="Issue not found")


@router.get("/{name}", response_model=schemas.InferenceDeployResponse)
def get_inference_deployment(name: str, db: Session = Depends(get_db)):
    """Get a single inference deployment by name."""
    deployment = inference_service.get_deployment(db, name)
    if not deployment:
        raise HTTPException(status_code=404, detail=f"Deployment '{name}' not found")
    return deployment


@router.get("/{name}/status", response_model=schemas.InferenceStatusResponse)
def get_inference_deployment_status(name: str, db: Session = Depends(get_db)):
    """Get live status of an inference deployment from Kubernetes."""
    api_url, token = _get_cluster_credentials(db)

    status = inference_service.get_deployment_status(
        db=db, name=name, cluster_api_url=api_url, cluster_token=token
    )
    if not status:
        raise HTTPException(status_code=404, detail=f"Deployment '{name}' not found")
    return status


@router.put("/{name}", response_model=dict)
def update_inference_deployment(
    name: str,
    request: schemas.InferenceUpdateRequest,
    db: Session = Depends(get_db),
):
    """Update an inference deployment (scale, resources, etc.)."""
    api_url, token = _get_cluster_credentials(db)

    success, message = inference_service.update_deployment(
        db=db, name=name, request=request,
        cluster_api_url=api_url, cluster_token=token,
    )

    if not success:
        raise HTTPException(status_code=400, detail=message)

    return {"success": True, "message": message}


@router.delete("/{name}", response_model=dict)
def delete_inference_deployment(name: str, db: Session = Depends(get_db)):
    """Delete an inference deployment and all associated Kubernetes resources."""
    api_url, token = _get_cluster_credentials(db)

    success, message = inference_service.delete_deployment(
        db=db, name=name, cluster_api_url=api_url, cluster_token=token
    )

    if not success:
        raise HTTPException(status_code=400, detail=message)

    return {"success": True, "message": message}


@router.delete("/id/{deployment_id}", response_model=dict)
def delete_inference_deployment_by_id(deployment_id: int, db: Session = Depends(get_db)):
    """Delete an inference deployment by DB id (handles legacy invalid names)."""
    deployment = db.query(models.InferenceDeployment).filter(
        models.InferenceDeployment.id == deployment_id
    ).first()
    if not deployment:
        raise HTTPException(status_code=404, detail=f"Deployment id '{deployment_id}' not found")

    api_url, token = _get_cluster_credentials(db)
    success, message = inference_service.delete_deployment(
        db=db, name=deployment.name, cluster_api_url=api_url, cluster_token=token
    )
    if not success:
        raise HTTPException(status_code=400, detail=message)
    return {"success": True, "message": message}


@router.post("/{name}/restart", response_model=dict)
def restart_inference_deployment(name: str, db: Session = Depends(get_db)):
    """Perform a rolling restart of an inference deployment."""
    api_url, token = _get_cluster_credentials(db)

    success, message = inference_service.restart_deployment(
        db=db, name=name, cluster_api_url=api_url, cluster_token=token
    )

    if not success:
        raise HTTPException(status_code=400, detail=message)

    return {"success": True, "message": message}


@router.post("/{name}/stop", response_model=dict)
def stop_inference_deployment(name: str, db: Session = Depends(get_db)):
    """Stop an inference deployment by scaling it to zero replicas."""
    api_url, token = _get_cluster_credentials(db)

    success, message = inference_service.stop_deployment(
        db=db, name=name, cluster_api_url=api_url, cluster_token=token
    )

    if not success:
        raise HTTPException(status_code=400, detail=message)

    return {"success": True, "message": message}


@router.get("/{name}/logs", response_model=dict)
def get_inference_deployment_logs(
    name: str,
    pod_name: Optional[str] = Query(None),
    tail_lines: int = Query(500, ge=1, le=10000),
    db: Session = Depends(get_db),
):
    """Get pod logs for an inference deployment."""
    if pod_name is not None and not inference_service._is_valid_k8s_name(pod_name):
        raise HTTPException(status_code=400, detail="Invalid pod_name")
    api_url, token = _get_cluster_credentials(db)

    success, logs = inference_service.get_pod_logs(
        db=db, name=name,
        cluster_api_url=api_url, cluster_token=token,
        pod_name=pod_name, tail_lines=tail_lines,
    )

    if not success:
        raise HTTPException(status_code=400, detail=logs)

    return {"logs": logs}


@router.post("/{name}/httproute", response_model=dict)
def create_inference_httproute(
    name: str,
    body: Optional[schemas.InferenceHttpRouteRequest] = Body(default=None),
    db: Session = Depends(get_db),
):
    """Create an HTTPRoute for external access to the inference API."""
    api_url, token = _get_cluster_credentials(db)
    hostname = (body.hostname if body else None) or None
    if hostname is not None:
        hostname = hostname.strip() or None

    success, message = inference_service.create_httproute(
        db=db,
        name=name,
        cluster_api_url=api_url,
        cluster_token=token,
        hostname=hostname,
    )

    if not success:
        raise HTTPException(status_code=400, detail=message)

    deployment = inference_service.get_deployment(db, name)
    return {
        "success": True,
        "message": message,
        "hostname": deployment.external_endpoint if deployment else None,
    }


@router.post("/{name}/add-to-gateway", response_model=dict)
def add_inference_model_to_gateway(name: str, db: Session = Depends(get_db)):
    """Register an inference model in LiteLLM gateway."""
    success, message, gateway_response = inference_service.add_model_to_gateway(
        db=db,
        name=name,
    )
    if not success:
        raise HTTPException(status_code=400, detail=message)

    return {
        "success": True,
        "message": message,
        "gateway_response": gateway_response,
    }
