"""SBOM Security Center API (admin-only).

One SBOM per product (registry image, cluster workload image, or uploaded
file), matched against OSV.dev, with a *verified* fixed version per vulnerable
package. Logic lives in ``app/services/sbom_service.py`` (storage/parsing/
aggregation), ``sbom_vuln_service.py`` (OSV + fix verification) and
``sbom_sources.py`` (registry/trivy/cluster + background jobs). Leaked-credential
findings (masked previews only, never raw values) live in ``sbom_secrets.py``.

Authorization: router-level ``require_admin`` AND deliberately absent from
``main.py``'s ``VIEWER_ALLOWED_PREFIXES`` (deny-by-default middleware), so
viewers never reach these routes.
"""
import json
import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Path, Request, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app import models, schemas
from app.config import settings
from app.database import get_db
from app.services import sbom_scheduler, sbom_secrets, sbom_service, sbom_sources
from app.services.security_audit_service import is_trivy_operator_installed

logger = logging.getLogger(__name__)


def require_admin(request: Request) -> None:
    """Defense in depth on top of the RBAC middleware (see module docstring)."""
    if getattr(request.state, "role", None) != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required")


router = APIRouter(prefix="/api/sbom", tags=["sbom"], dependencies=[Depends(require_admin)])


def _get_doc(db: Session, doc_id: int) -> models.SbomDocument:
    doc = db.get(models.SbomDocument, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="SBOM document not found")
    return doc


def _summary(doc: models.SbomDocument) -> schemas.SbomDocumentSummary:
    return schemas.SbomDocumentSummary(**sbom_service.document_summary(doc))


@router.get("/status", response_model=schemas.SbomStatusResponse)
def get_status(db: Session = Depends(get_db)) -> schemas.SbomStatusResponse:
    available, version = sbom_sources.trivy_status()
    try:
        operator_installed = is_trivy_operator_installed(db)
    except Exception:
        operator_installed = False
    return schemas.SbomStatusResponse(
        trivy_available=available,
        trivy_version=version,
        trivy_operator_installed=operator_installed,
        registry_host=sbom_sources.registry_host(db),
        osv_api_url=settings.sbom_osv_api_url,
    )


@router.get("/scan", response_model=schemas.SbomScanStateResponse)
def get_scan_state(db: Session = Depends(get_db)) -> schemas.SbomScanStateResponse:
    """Full vulnerability scan status: last run, next scheduled run, progress."""
    return schemas.SbomScanStateResponse(**sbom_scheduler.state_dict(db))


@router.post("/scan", response_model=schemas.SbomScanStateResponse, status_code=status.HTTP_202_ACCEPTED)
def run_scan_now(db: Session = Depends(get_db)) -> schemas.SbomScanStateResponse:
    """Start a full scan now (same work as the scheduled one); 409 if one is running."""
    try:
        sbom_scheduler.run_now()
    except sbom_scheduler.ScanAlreadyRunning as e:
        raise HTTPException(status_code=409, detail=str(e))
    return schemas.SbomScanStateResponse(**sbom_scheduler.state_dict(db))


@router.get("/summary", response_model=schemas.SbomSummaryResponse)
def get_summary(db: Session = Depends(get_db)) -> schemas.SbomSummaryResponse:
    return schemas.SbomSummaryResponse(**sbom_service.summary(db))


@router.get("/documents", response_model=List[schemas.SbomDocumentSummary])
def list_documents(db: Session = Depends(get_db)) -> List[schemas.SbomDocumentSummary]:
    return [_summary(doc) for doc in sbom_service.list_documents(db)]


@router.get("/documents/{doc_id}", response_model=schemas.SbomDocumentDetail)
def get_document(doc_id: int, db: Session = Depends(get_db)) -> schemas.SbomDocumentDetail:
    return schemas.SbomDocumentDetail(**sbom_service.document_detail(_get_doc(db, doc_id)))


@router.get("/documents/{doc_id}/export", response_class=FileResponse)
def export_document(doc_id: int, db: Session = Depends(get_db)) -> FileResponse:
    doc = _get_doc(db, doc_id)
    path = sbom_service.raw_file(doc)
    if path is None:
        raise HTTPException(status_code=404, detail="Raw SBOM file is not available for this document")
    return FileResponse(path, media_type="application/json", filename=sbom_service.export_filename(doc))


@router.delete("/documents/{doc_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def delete_document(doc_id: int, db: Session = Depends(get_db)) -> Response:
    doc = _get_doc(db, doc_id)
    sbom_service.delete_raw(doc)
    db.delete(doc)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/documents/{doc_id}/analyze",
    response_model=schemas.SbomDocumentSummary,
    status_code=status.HTTP_202_ACCEPTED,
)
def analyze_document(doc_id: int, db: Session = Depends(get_db)) -> schemas.SbomDocumentSummary:
    doc = sbom_sources.queue_document(db, _get_doc(db, doc_id))
    return _summary(doc)


@router.post("/analyze-all", response_model=schemas.SbomQueuedCount, status_code=status.HTTP_202_ACCEPTED)
def analyze_all(db: Session = Depends(get_db)) -> schemas.SbomQueuedCount:
    queued = 0
    for doc in sbom_service.list_documents(db):
        if sbom_sources.is_inflight(doc.id):
            continue
        sbom_sources.queue_document(db, doc)
        queued += 1
    return schemas.SbomQueuedCount(queued=queued)


@router.post("/upload", response_model=schemas.SbomDocumentSummary, status_code=status.HTTP_201_CREATED)
async def upload_sbom(
    file: UploadFile = File(...),
    product: str = Form(...),
    version: Optional[str] = Form(None),
    db: Session = Depends(get_db),
) -> schemas.SbomDocumentSummary:
    product_name = (product or "").strip()
    if not product_name:
        raise HTTPException(status_code=400, detail="product is required")
    if len(product_name) > 200 or len((version or "").strip()) > 100:
        raise HTTPException(status_code=400, detail="product/version too long")
    data = await file.read(sbom_service.MAX_UPLOAD_BYTES + 1)
    if len(data) > sbom_service.MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="SBOM file exceeds the 20 MB limit")
    try:
        parsed = sbom_service.load_sbom_bytes(data)
        fmt, components = sbom_service.parse_sbom(parsed)
    except sbom_service.SbomParseError as e:
        raise HTTPException(status_code=400, detail=str(e))

    doc = models.SbomDocument(
        source="upload",
        product=product_name,
        version=(version or "").strip(),
        status="analyzing",
    )
    db.add(doc)
    db.flush()
    sbom_service.store_raw(doc, data)
    sbom_service.set_components(doc, fmt, components)
    db.commit()
    db.refresh(doc)
    sbom_sources.submit_analysis(doc.id)
    return _summary(doc)


@router.get("/registry/images", response_model=schemas.SbomRegistryImagesResponse)
def registry_images(db: Session = Depends(get_db)) -> schemas.SbomRegistryImagesResponse:
    return schemas.SbomRegistryImagesResponse(**sbom_sources.list_registry_images(db))


@router.post("/registry/scan", response_model=schemas.SbomQueuedDocuments, status_code=status.HTTP_202_ACCEPTED)
def registry_scan(
    body: schemas.SbomRegistryScanRequest, db: Session = Depends(get_db)
) -> schemas.SbomQueuedDocuments:
    refs: List[str] = []
    for raw in body.images:
        ref = (raw or "").strip()
        if ref and ref not in refs:
            refs.append(ref)
    invalid = [r for r in refs if not sbom_sources.validate_image_ref(r)]
    if invalid or not refs:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid image reference(s): {', '.join(json.dumps(r) for r in invalid[:10])}"
            if invalid
            else "No images given",
        )
    docs: List[models.SbomDocument] = []
    for ref in refs:
        existing = sbom_service.find_by_image(db, "registry", ref)
        if existing is not None and sbom_sources.is_inflight(existing.id):
            docs.append(existing)
            continue
        _, repo, tag = sbom_sources.split_image_ref(ref)
        doc = sbom_service.upsert_image_document(
            db, source="registry", image_ref=ref, product=repo, version=tag, status="pending"
        )
        doc.components_json = "[]"
        doc.component_count = 0
        docs.append(doc)
    db.commit()
    for doc in docs:
        if doc.status == "pending":
            sbom_sources.submit_registry_scan(doc.id)
    return schemas.SbomQueuedDocuments(queued=[_summary(d) for d in docs])


@router.post("/cluster/import", response_model=schemas.SbomQueuedDocuments, status_code=status.HTTP_202_ACCEPTED)
def cluster_import(db: Session = Depends(get_db)) -> schemas.SbomQueuedDocuments:
    try:
        docs = sbom_sources.import_cluster_documents(db)
    except sbom_sources.SbomSourceError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return schemas.SbomQueuedDocuments(queued=[_summary(d) for d in docs])


@router.post(
    "/cluster/config-scan", response_model=schemas.SbomQueuedDocuments, status_code=status.HTTP_202_ACCEPTED
)
def cluster_config_scan(db: Session = Depends(get_db)) -> schemas.SbomQueuedDocuments:
    """Run the native leaked-credential scan of cluster configuration (pod env
    literals + ConfigMaps) now; one document per namespace with findings."""
    try:
        docs = sbom_secrets.scan_cluster_config(db)
    except sbom_secrets.ClusterNotConnected as e:
        raise HTTPException(status_code=409, detail=str(e))
    except sbom_secrets.SecretScanError as e:
        raise HTTPException(status_code=502, detail=str(e))
    return schemas.SbomQueuedDocuments(queued=[_summary(d) for d in docs])


# --- leaked credentials ------------------------------------------------------------


@router.get("/secrets", response_model=List[schemas.SbomSecretRow])
def list_secrets(
    product_id: Optional[int] = None,
    q: Optional[str] = None,
    include_ignored: bool = False,
    db: Session = Depends(get_db),
) -> List[schemas.SbomSecretRow]:
    """One row per leaked credential (fingerprint). Only masked previews, never raw values."""
    rows = sbom_secrets.aggregate_secrets(db, product_id=product_id, q=q, include_ignored=include_ignored)
    return [schemas.SbomSecretRow(**row) for row in rows]


@router.post("/secrets/upload", response_model=schemas.SbomDocumentSummary, status_code=status.HTTP_201_CREATED)
async def upload_secret_report(
    file: UploadFile = File(...),
    product: str = Form(...),
    version: Optional[str] = Form(None),
    db: Session = Depends(get_db),
) -> schemas.SbomDocumentSummary:
    """Trivy (``--scanners secret -f json``) or Gitleaks JSON report. Raw secrets in
    the report are masked + hashed during parsing; the file itself is never stored."""
    product_name = (product or "").strip()
    version_name = (version or "").strip()
    if not product_name:
        raise HTTPException(status_code=400, detail="product is required")
    if len(product_name) > 200 or len(version_name) > 100:
        raise HTTPException(status_code=400, detail="product/version too long")
    data = await file.read(sbom_service.MAX_UPLOAD_BYTES + 1)
    if len(data) > sbom_service.MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Report file exceeds the 20 MB limit")
    try:
        parsed = sbom_secrets.load_report_bytes(data)
        del data
        _, findings = sbom_secrets.parse_report(parsed, source="upload", product=product_name)
        del parsed
    except sbom_secrets.SecretReportParseError as e:
        raise HTTPException(status_code=400, detail=str(e))

    doc = (
        db.query(models.SbomDocument)
        .filter(models.SbomDocument.source == "upload")
        .filter(models.SbomDocument.product == product_name)
        .filter(models.SbomDocument.version == version_name)
        .order_by(models.SbomDocument.id.asc())
        .first()
    )
    if doc is None:
        doc = models.SbomDocument(
            source="upload",
            product=product_name,
            version=version_name,
            status="ready",
            components_json="[]",
            component_count=0,
        )
        db.add(doc)
    sbom_secrets.apply_secrets(doc, findings, ignored=sbom_secrets.ignored_fingerprints(db))
    db.commit()
    db.refresh(doc)
    return _summary(doc)


def _username(request: Request) -> str:
    user = getattr(request.state, "user", None)
    if isinstance(user, dict):
        return str(user.get("preferred_username") or user.get("email") or user.get("sub") or "admin")
    return str(getattr(user, "username", None) or getattr(user, "email", None) or "admin")


_FINGERPRINT_PATH = Path(..., pattern=sbom_secrets.FINGERPRINT_RE.pattern)


@router.post(
    "/secrets/{fingerprint}/ignore", status_code=status.HTTP_204_NO_CONTENT, response_class=Response
)
def ignore_secret(
    body: schemas.SbomSecretIgnoreRequest,
    request: Request,
    fingerprint: str = _FINGERPRINT_PATH,
    db: Session = Depends(get_db),
) -> Response:
    if not sbom_secrets.fingerprint_exists(db, fingerprint):
        raise HTTPException(status_code=404, detail="Leaked credential not found")
    sbom_secrets.ignore(db, fingerprint, body.reason, _username(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/secrets/{fingerprint}/ignore", status_code=status.HTTP_204_NO_CONTENT, response_class=Response
)
def unignore_secret(fingerprint: str = _FINGERPRINT_PATH, db: Session = Depends(get_db)) -> Response:
    sbom_secrets.unignore(db, fingerprint)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/fixes", response_model=List[schemas.SbomFixRow])
def list_fixes(product_id: Optional[int] = None, db: Session = Depends(get_db)) -> List[schemas.SbomFixRow]:
    """Upgrade to-do list: one row per vulnerable package, worst first."""
    rows = sbom_service.aggregate_fixes(sbom_service.list_documents(db), product_id=product_id)
    return [schemas.SbomFixRow(**row) for row in rows]


@router.get("/vulnerabilities", response_model=List[schemas.SbomVulnerabilityRow])
def list_vulnerabilities(
    severity: Optional[str] = None,
    product_id: Optional[int] = None,
    q: Optional[str] = None,
    db: Session = Depends(get_db),
) -> List[schemas.SbomVulnerabilityRow]:
    rows = sbom_service.aggregate_vulnerabilities(
        sbom_service.list_documents(db), severity=severity, product_id=product_id, q=q
    )
    return [schemas.SbomVulnerabilityRow(**row) for row in rows]
