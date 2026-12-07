"""
API routes for cluster security-audit findings: RBAC over-broad-permission
scan, NetworkPolicy coverage, pod/container hardening findings, (once
trivy-operator is installed) per-image CVE findings, and the Security Center's
Kubernetes permissions & isolation posture + connectivity test.

Authorization: router-level ``require_admin`` AND absent from ``main.py``'s
``VIEWER_ALLOWED_PREFIXES`` (deny-by-default middleware).
"""
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response, status
from sqlalchemy.orm import Session

from app import schemas
from app.config import settings
from app.database import get_db
from app.services import k8s_netprobe_service, k8s_posture_service, security_audit_service

logger = logging.getLogger(__name__)


def require_admin(request: Request) -> None:
    """Defense in depth on top of the RBAC middleware. When authz is disabled
    (dev/test only) the middleware sets no role, so there is nothing to check."""
    if settings.authz_disabled():
        return
    if getattr(request.state, "role", None) != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required")


router = APIRouter(prefix="/api/security-audit", tags=["security-audit"], dependencies=[Depends(require_admin)])

_FINGERPRINT_PATH = Path(..., pattern=k8s_posture_service.FINGERPRINT_RE.pattern)


def _username(request: Request) -> str:
    user = getattr(request.state, "user", None)
    if isinstance(user, dict):
        return str(user.get("preferred_username") or user.get("email") or user.get("sub") or "admin")
    return str(getattr(user, "username", None) or getattr(user, "email", None) or "admin")


@router.get("/status")
def get_status(db: Session = Depends(get_db)):
    """Whether trivy-operator (image CVE scanning) is installed."""
    try:
        return {"trivy_operator_installed": security_audit_service.is_trivy_operator_installed(db)}
    except Exception as e:
        logger.error(f"Error fetching security audit status: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching security audit status: {str(e)}",
        )


@router.get("/rbac")
def get_rbac(db: Session = Depends(get_db)):
    """RBAC over-broad-permission findings (cluster-admin / wildcard bindings)."""
    try:
        return security_audit_service.get_rbac_findings(db)
    except Exception as e:
        logger.error(f"Error fetching RBAC findings: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching RBAC findings: {str(e)}",
        )


@router.get("/network-policies")
def get_network_policies(db: Session = Depends(get_db)):
    """Namespaces with zero NetworkPolicy objects."""
    try:
        return security_audit_service.get_network_policy_coverage(db)
    except Exception as e:
        logger.error(f"Error fetching NetworkPolicy coverage: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching NetworkPolicy coverage: {str(e)}",
        )


@router.get("/workload-hardening")
def get_workload_hardening(db: Session = Depends(get_db)):
    """Pod/container hardening findings: privileged, non-root, privilege
    escalation, and missing CPU/memory limits."""
    try:
        return security_audit_service.get_workload_hardening_findings(db)
    except Exception as e:
        logger.error(f"Error fetching workload hardening findings: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching workload hardening findings: {str(e)}",
        )


@router.get("/image-vulnerabilities")
def get_image_vulnerabilities(severity_threshold: str = "HIGH", db: Session = Depends(get_db)):
    """Aggregated per-image vulnerability counts at/above `severity_threshold`,
    sourced from trivy-operator's VulnerabilityReport CRs."""
    try:
        return security_audit_service.get_image_vulnerabilities(
            db, severity_threshold=severity_threshold
        )
    except Exception as e:
        logger.error(f"Error fetching image vulnerabilities: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching image vulnerabilities: {str(e)}",
        )


# --- Kubernetes permissions & isolation (Security Center) ------------------------------


@router.get("/posture", response_model=schemas.K8sPostureResponse)
def get_posture(include_system: bool = False, db: Session = Depends(get_db)) -> schemas.K8sPostureResponse:
    """Static permissions/workloads/exposure/network findings (cached 60 s), with
    accepted risks flagged and connectivity-test findings merged in."""
    return schemas.K8sPostureResponse(**k8s_posture_service.get_posture(db, include_system=include_system))


@router.post("/posture/{fingerprint}/accept", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def accept_posture_finding(
    body: schemas.K8sPostureAcceptRequest,
    request: Request,
    fingerprint: str = _FINGERPRINT_PATH,
    db: Session = Depends(get_db),
) -> Response:
    k8s_posture_service.accept(db, fingerprint, body.reason, _username(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/posture/{fingerprint}/accept", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def unaccept_posture_finding(fingerprint: str = _FINGERPRINT_PATH, db: Session = Depends(get_db)) -> Response:
    k8s_posture_service.unaccept(db, fingerprint)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/connectivity-test", response_model=schemas.K8sNetprobeStartResponse, status_code=status.HTTP_202_ACCEPTED
)
def start_connectivity_test(
    request: Request, include_system: bool = False, db: Session = Depends(get_db)
) -> schemas.K8sNetprobeStartResponse:
    """Creates two temporary namespaces + test pods, checks NetworkPolicy enforcement,
    then deletes everything. 409 if a test is already running or no cluster is connected."""
    try:
        run_id = k8s_netprobe_service.start_run(db, include_system=include_system, started_by=_username(request))
    except (k8s_netprobe_service.NetprobeAlreadyRunning, k8s_netprobe_service.ClusterNotConnected) as e:
        raise HTTPException(status_code=409, detail=str(e))
    return schemas.K8sNetprobeStartResponse(run_id=run_id)


@router.get("/connectivity-test", response_model=schemas.K8sNetprobeRunResponse)
def get_connectivity_test(db: Session = Depends(get_db)) -> schemas.K8sNetprobeRunResponse:
    """The latest connectivity test run; 404 if none has run yet."""
    run: Optional[dict] = k8s_netprobe_service.latest_run(db)
    if run is None:
        raise HTTPException(status_code=404, detail="No connectivity test has run yet")
    return schemas.K8sNetprobeRunResponse(**run)
