"""SBOM Security Center -- SBOM acquisition + background jobs.

* registry: list the platform OCI registry (Zot, Registry HTTP API v2) and
  generate CycloneDX SBOMs with ``trivy image`` (SBOM only, no vuln scan).
* cluster: import trivy-operator ``SbomReport`` CRs (one document per image).
* jobs: generation/analysis run on a small bounded ThreadPoolExecutor, each job
  with its own ``SessionLocal()`` (same pattern as the assistant router's
  background threads).

Security notes: trivy is invoked with an argv list (never a shell), image refs
are validated against ``IMAGE_REF_RE`` first, and registry credentials are
handed to trivy only through ``TRIVY_USERNAME``/``TRIVY_PASSWORD`` env vars.
Secrets are never logged.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import httpx
from kubernetes.client.rest import ApiException
from sqlalchemy.orm import Session

from app import models
from app.config import settings
from app.database import SessionLocal
from app.services import sbom_secrets, sbom_service, sbom_vuln_service
from app.services.management_service import REGISTRY_HOST as DEFAULT_REGISTRY_HOST
from app.services.registry_credentials_service import decrypt_secret
from app.services.security_audit_service import (
    TRIVY_GROUP,
    TRIVY_VERSION,
    _custom_objects_api,
    is_trivy_operator_installed,
)

logger = logging.getLogger(__name__)

SBOM_REPORT_PLURAL = "sbomreports"
EXPOSED_SECRET_REPORT_PLURAL = "exposedsecretreports"
IMAGE_REF_RE = re.compile(
    r"^[a-z0-9][a-z0-9.\-:]*(/[a-z0-9._\-]+)+(:[A-Za-z0-9._\-]{1,128}|@sha256:[a-f0-9]{64})$"
)
MAX_REGISTRY_REPOS = 500
MAX_TRIVY_OUTPUT_BYTES = 200 * 1024 * 1024
REGISTRY_TIMEOUT = httpx.Timeout(15.0, connect=10.0)

TRIVY_OPERATOR_MISSING_MESSAGE = (
    "trivy-operator is not installed; install it from the Security catalog category "
    "(with operator.sbomGenerationEnabled) to import SBOMs for cluster workloads."
)


class SbomSourceError(RuntimeError):
    """Readable, user-facing failure from a source (registry/trivy/cluster)."""


# --- registry host + credentials -------------------------------------------------


def _host_only(value: str) -> str:
    v = value.strip()
    for prefix in ("https://", "http://"):
        if v.lower().startswith(prefix):
            v = v[len(prefix):]
    return v.split("/", 1)[0].lower()


def registry_host(db: Session) -> str:
    if settings.sbom_registry_host.strip():
        return _host_only(settings.sbom_registry_host)
    try:
        cluster = db.query(models.Cluster).filter(models.Cluster.is_connected == True).first()  # noqa: E712
    except Exception:
        cluster = None
    if cluster and cluster.default_image_registry:
        host = _host_only(cluster.default_image_registry)
        if host:
            return host
    return DEFAULT_REGISTRY_HOST


def registry_credentials(db: Session, host: str) -> Optional[Tuple[str, str]]:
    """(username, password) for ``host``: a stored RegistryCredential, else the
    dev-mcp registry settings (only for the platform's own registry host, so
    scanning a third-party ref never hands it our Zot creds), else None."""
    want = _host_only(host)
    try:
        rows = db.query(models.RegistryCredential).all()
    except Exception:
        rows = []
    for row in rows:
        if _host_only(row.registry_host) != want:
            continue
        try:
            return row.username, decrypt_secret(row.password_encrypted)
        except ValueError as e:
            logger.warning("Stored registry credential %r could not be decrypted: %s", row.name, e)
            break
    if settings.dev_mcp_registry_username and want == registry_host(db):
        return settings.dev_mcp_registry_username, settings.dev_mcp_registry_password
    return None


# --- registry listing -------------------------------------------------------------


def _tag_sort_key() -> Any:
    return sbom_vuln_service.version_sort_key("")


def list_registry_images(db: Session) -> Dict[str, Any]:
    host = registry_host(db)
    creds = registry_credentials(db, host)
    auth = httpx.BasicAuth(*creds) if creds else None
    images: List[Dict[str, Any]] = []
    try:
        # verify=False: the platform registry is Zot behind a self-signed cert (same as dev-mcp).
        with httpx.Client(verify=False, timeout=REGISTRY_TIMEOUT, auth=auth) as client:
            repos: List[str] = []
            url: Optional[str] = f"https://{host}/v2/_catalog?n=1000"
            while url and len(repos) < MAX_REGISTRY_REPOS:
                resp = client.get(url)
                resp.raise_for_status()
                repos.extend(str(r) for r in (resp.json() or {}).get("repositories") or [])
                url = _next_link(resp, host)
            for repo in sorted(set(repos))[:MAX_REGISTRY_REPOS]:
                try:
                    tr = client.get(f"https://{host}/v2/{quote(repo, safe='/')}/tags/list")
                    tr.raise_for_status()
                    tags = [str(t) for t in ((tr.json() or {}).get("tags") or [])]
                except (httpx.HTTPError, ValueError) as e:
                    logger.info("SBOM registry: tags for %s unavailable: %s", repo, type(e).__name__)
                    continue
                if not tags:
                    continue
                tags.sort(key=_tag_sort_key(), reverse=True)
                if "latest" in tags:
                    tags.remove("latest")
                    tags.insert(0, "latest")
                images.append({"repository": repo, "tags": tags, "ref_latest": f"{host}/{repo}:{tags[0]}"})
    except httpx.HTTPStatusError as e:
        return {
            "registry_host": host,
            "images": images,
            "error": f"Registry {host} returned HTTP {e.response.status_code}"
            + (" (check registry credentials)" if e.response.status_code in (401, 403) else ""),
        }
    except (httpx.HTTPError, ValueError) as e:
        return {"registry_host": host, "images": images, "error": f"Could not reach registry {host}: {type(e).__name__}"}
    return {"registry_host": host, "images": images}


def _next_link(resp: httpx.Response, host: str) -> Optional[str]:
    link = resp.headers.get("Link") or ""
    m = re.search(r"<([^>]+)>\s*;\s*rel=\"?next\"?", link)
    if not m:
        return None
    target = m.group(1)
    if target.startswith("/"):
        return f"https://{host}{target}"
    if target.startswith(f"https://{host}/"):
        return target
    return None  # never follow a pagination link off-registry


# --- trivy ---------------------------------------------------------------------------


def validate_image_ref(ref: str) -> bool:
    return bool(ref) and len(ref) <= 512 and IMAGE_REF_RE.match(ref) is not None


def split_image_ref(ref: str) -> Tuple[str, str, str]:
    """(host, repository path, tag-or-digest) for a validated ref."""
    host, _, rest = ref.partition("/")
    if "@" in rest:
        repo, _, digest = rest.partition("@")
        return host, repo, digest
    repo, _, tag = rest.rpartition(":")
    return host, repo, tag


def trivy_binary() -> Optional[str]:
    return shutil.which(settings.sbom_trivy_path)


def trivy_status() -> Tuple[bool, Optional[str]]:
    binary = trivy_binary()
    if not binary:
        return False, None
    try:
        proc = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=15, check=False)
    except (OSError, subprocess.SubprocessError):
        return False, None
    if proc.returncode != 0:
        return False, None
    out = proc.stdout or ""
    m = re.search(r"Version:\s*v?([0-9][^\s]*)", out)
    if m:
        return True, m.group(1)
    first = out.strip().splitlines()[:1]
    return True, (first[0] if first else None)


def generate_image_sbom(db: Session, image_ref: str) -> bytes:
    """Run ``trivy image`` (SBOM only) and return the CycloneDX JSON bytes."""
    return _run_trivy_image(db, image_ref, ["--format", "cyclonedx"], what="SBOM")


def generate_image_secrets(db: Session, image_ref: str) -> bytes:
    """Run ``trivy image --scanners secret`` and return its JSON report bytes
    (trivy masks the matched secret itself; the bytes are only parsed in memory)."""
    return _run_trivy_image(db, image_ref, ["--format", "json", "--scanners", "secret"], what="secret scan")


def _run_trivy_image(db: Session, image_ref: str, mode_args: List[str], what: str) -> bytes:
    if not validate_image_ref(image_ref):
        raise SbomSourceError(f"Invalid image reference: {image_ref!r}")
    binary = trivy_binary()
    if not binary:
        raise SbomSourceError(
            f"trivy binary not found ({settings.sbom_trivy_path!r}); SBOM generation for registry "
            "images is unavailable. Upload an SBOM or import cluster SbomReports instead."
        )
    host, _, _ = split_image_ref(image_ref)
    env = {k: v for k, v in os.environ.items() if not k.startswith("TRIVY_")}
    env["TRIVY_NO_PROGRESS"] = "true"
    creds = registry_credentials(db, host)
    if creds:
        env["TRIVY_USERNAME"], env["TRIVY_PASSWORD"] = creds
    argv = [
        binary, "image", "--quiet", *mode_args, "--offline-scan",
        "--skip-db-update", "--skip-java-db-update", "--insecure", image_ref,
    ]
    try:
        proc = subprocess.run(
            argv, capture_output=True, timeout=settings.sbom_scan_timeout_sec, env=env, check=False
        )
    except subprocess.TimeoutExpired as e:
        raise SbomSourceError(f"trivy timed out after {settings.sbom_scan_timeout_sec}s") from e
    except OSError as e:
        raise SbomSourceError(f"Could not run trivy: {e}") from e
    if proc.returncode != 0:
        stderr = (proc.stderr or b"").decode("utf-8", "replace").strip()
        if creds and creds[1]:
            stderr = stderr.replace(creds[1], "***")
        tail = "\n".join(stderr.splitlines()[-8:])[:2000]
        raise SbomSourceError(f"trivy exited with code {proc.returncode}: {tail or 'no output'}")
    out = proc.stdout or b""
    if not out.strip():
        raise SbomSourceError(f"trivy produced no {what} output")
    if len(out) > MAX_TRIVY_OUTPUT_BYTES:
        raise SbomSourceError(f"trivy {what} output is unexpectedly large")
    return out


# --- cluster import (trivy-operator SbomReport CRs) -----------------------------------


def _report_image_ref(report: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    """(image_ref, product, version) from a SbomReport's ``report`` block."""
    artifact = report.get("artifact") or {}
    repo = str(artifact.get("repository") or "").strip()
    if not repo:
        return None
    server = str((report.get("registry") or {}).get("server") or "").strip()
    tag = str(artifact.get("tag") or "").strip()
    digest = str(artifact.get("digest") or "").strip()
    base = f"{server}/{repo}" if server else repo
    if tag:
        return f"{base}:{tag}", repo, tag
    if digest:
        return f"{base}@{digest}", repo, digest[:19]
    return base, repo, ""


def collect_cluster_sbom_reports(db: Session) -> List[Dict[str, Any]]:
    """One entry per unique image: {image_ref, product, version, namespaces, bom}.

    Raises SbomSourceError if trivy-operator / the SbomReport CRD isn't available.
    """
    if not is_trivy_operator_installed(db):
        raise SbomSourceError(TRIVY_OPERATOR_MISSING_MESSAGE)
    api = _custom_objects_api(db)
    if api is None:
        raise SbomSourceError("No cluster connected")
    try:
        result = api.list_cluster_custom_object(group=TRIVY_GROUP, version=TRIVY_VERSION, plural=SBOM_REPORT_PLURAL)
    except ApiException as e:
        if e.status == 404:
            raise SbomSourceError(
                "SbomReport CRD not found — trivy-operator is installed but SBOM generation is not "
                "enabled (operator.sbomGenerationEnabled) or the CRDs are outdated."
            ) from e
        raise SbomSourceError(f"Error listing SbomReports: {e.reason}") from e
    except Exception as e:
        raise SbomSourceError(f"Error listing SbomReports: {e}") from e

    items = (result.get("items") if isinstance(result, dict) else None) or []
    images: Dict[str, Dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        report = item.get("report") or {}
        ref = _report_image_ref(report)
        bom = report.get("components")
        if ref is None or not isinstance(bom, dict):
            continue
        image_ref, product, version = ref
        namespace = (item.get("metadata") or {}).get("namespace")
        entry = images.get(image_ref)
        if entry is None:
            bom = dict(bom)
            bom.setdefault("bomFormat", "CycloneDX")
            entry = {"image_ref": image_ref, "product": product, "version": version, "namespaces": set(), "bom": bom}
            images[image_ref] = entry
        if namespace:
            entry["namespaces"].add(str(namespace))
    out = []
    for entry in images.values():
        entry["namespaces"] = sorted(entry["namespaces"])
        out.append(entry)
    return sorted(out, key=lambda e: e["image_ref"])


def collect_cluster_secret_reports(db: Session) -> Optional[Dict[str, Dict[str, Any]]]:
    """image_ref -> {product, version, namespaces, reports: [report]} from trivy-operator
    ``ExposedSecretReport`` CRs (cluster-wide). None when the CRD/listing is unavailable
    (secret scanning off, older operator) -- callers then leave secrets untouched."""
    api = _custom_objects_api(db)
    if api is None:
        return None
    try:
        result = api.list_cluster_custom_object(
            group=TRIVY_GROUP, version=TRIVY_VERSION, plural=EXPOSED_SECRET_REPORT_PLURAL
        )
    except ApiException as e:
        logger.info("SBOM cluster import: ExposedSecretReports unavailable (HTTP %s)", e.status)
        return None
    except Exception as e:
        logger.info("SBOM cluster import: ExposedSecretReports unavailable (%s)", type(e).__name__)
        return None
    items = (result.get("items") if isinstance(result, dict) else None) or []
    images: Dict[str, Dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        report = item.get("report") or {}
        ref = _report_image_ref(report) if isinstance(report, dict) else None
        if ref is None:
            continue
        image_ref, product, version = ref
        entry = images.setdefault(
            image_ref, {"product": product, "version": version, "namespaces": set(), "reports": []}
        )
        entry["reports"].append(report)
        namespace = (item.get("metadata") or {}).get("namespace")
        if namespace:
            entry["namespaces"].add(str(namespace))
    return images


def _apply_cluster_secrets(
    db: Session, docs: List[models.SbomDocument], secret_images: Dict[str, Dict[str, Any]]
) -> List[models.SbomDocument]:
    """Attach ExposedSecretReport findings to the cluster document of each image;
    create a (component-less) document for images that have no SbomReport."""
    ignored = sbom_secrets.ignored_fingerprints(db)
    by_ref = {d.image_ref: d for d in docs if d.image_ref}
    created: List[models.SbomDocument] = []
    for image_ref, entry in secret_images.items():
        doc = by_ref.get(image_ref) or sbom_service.find_by_image(db, "cluster", image_ref)
        if doc is None:
            doc = models.SbomDocument(
                source="cluster",
                image_ref=image_ref,
                product=entry["product"],
                version=entry["version"],
                namespaces_json=json.dumps(sorted(entry["namespaces"])),
                status="ready",
                components_json="[]",
                component_count=0,
                analyzed_at=datetime.utcnow(),
            )
            db.add(doc)
            created.append(doc)
        findings: List[Dict[str, Any]] = []
        for report in entry["reports"]:
            findings.extend(sbom_secrets.parse_exposed_secret_report(report, product=doc.product))
        sbom_secrets.apply_secrets(doc, findings, ignored=ignored)
        by_ref[image_ref] = doc
    # The listing is cluster-wide, so any other cluster image has nothing exposed now.
    others = db.query(models.SbomDocument).filter(models.SbomDocument.source == "cluster").all()
    for doc in {id(d): d for d in [*docs, *others]}.values():
        if doc.image_ref and doc.image_ref not in secret_images:
            sbom_secrets.apply_secrets(doc, [], ignored=ignored)
    db.flush()
    return created


def import_cluster_documents(db: Session, submit: bool = True) -> List[models.SbomDocument]:
    """Upsert one document per cluster image and queue its analysis
    (``submit=False``: caller — the full scan — analyzes them itself). Also imports
    trivy-operator ExposedSecretReports as leaked-credential findings."""
    entries = collect_cluster_sbom_reports(db)
    docs: List[models.SbomDocument] = []
    for entry in entries:
        doc = sbom_service.upsert_image_document(
            db,
            source="cluster",
            image_ref=entry["image_ref"],
            product=entry["product"],
            version=entry["version"],
            namespaces=entry["namespaces"],
            status="analyzing",
        )
        raw = json.dumps(entry["bom"]).encode("utf-8")
        try:
            fmt, components = sbom_service.parse_sbom(entry["bom"])
        except sbom_service.SbomParseError as e:
            doc.status = "error"
            doc.error = str(e)
            docs.append(doc)
            continue
        sbom_service.store_raw(doc, raw)
        sbom_service.set_components(doc, fmt, components)
        docs.append(doc)
    secret_images = collect_cluster_secret_reports(db)
    if secret_images is not None:
        docs.extend(_apply_cluster_secrets(db, docs, secret_images))
    db.commit()
    if submit:
        for doc in docs:
            if doc.status == "analyzing":
                submit_analysis(doc.id)
    return docs


# --- jobs -----------------------------------------------------------------------------

_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="sbom")
_inflight_lock = threading.Lock()
_inflight: set = set()


def _submit(doc_id: int, fn: Any) -> bool:
    with _inflight_lock:
        if doc_id in _inflight:
            return False
        _inflight.add(doc_id)

    def run() -> None:
        try:
            fn(doc_id)
        except Exception:
            logger.exception("SBOM job for document %s failed", doc_id)
        finally:
            with _inflight_lock:
                _inflight.discard(doc_id)

    _executor.submit(run)
    return True


def is_inflight(doc_id: int) -> bool:
    with _inflight_lock:
        return doc_id in _inflight


def submit_registry_scan(doc_id: int) -> bool:
    return _submit(doc_id, _run_registry_scan)


def submit_analysis(doc_id: int) -> bool:
    return _submit(doc_id, _run_analysis)


def _fail(db: Session, doc: models.SbomDocument, message: str) -> None:
    doc.status = "error"
    doc.error = message
    db.commit()


def _run_registry_scan(doc_id: int) -> None:
    db = SessionLocal()
    try:
        doc = db.get(models.SbomDocument, doc_id)
        if doc is None or not doc.image_ref:
            return
        doc.status = "generating"
        doc.error = None
        db.commit()
        try:
            raw = generate_image_sbom(db, doc.image_ref)
            parsed = json.loads(raw.decode("utf-8-sig"))
            fmt, components = sbom_service.parse_sbom(parsed)
        except (SbomSourceError, sbom_service.SbomParseError, ValueError) as e:
            doc = db.get(models.SbomDocument, doc_id)
            if doc is not None:
                _fail(db, doc, str(e))
            return
        doc = db.get(models.SbomDocument, doc_id)
        if doc is None:
            return  # deleted while generating
        sbom_service.store_raw(doc, raw)
        sbom_service.set_components(doc, fmt, components)
        doc.status = "analyzing"
        db.commit()
        _scan_image_secrets(db, doc_id)
        _analyze_in_session(db, doc_id)
    finally:
        db.close()


def _scan_image_secrets(db: Session, doc_id: int) -> None:
    """Leaked-credential scan of a registry image. Never fails the SBOM: errors are
    recorded as ``secrets_status="error"``. The trivy JSON is parsed in memory only."""
    doc = db.get(models.SbomDocument, doc_id)
    if doc is None or not doc.image_ref:
        return
    image_ref, source, product = doc.image_ref, doc.source, doc.product
    error: Optional[str] = None
    findings: List[Dict[str, Any]] = []
    try:
        data = generate_image_secrets(db, image_ref)
        parsed = json.loads(data.decode("utf-8-sig"))
        del data
        findings = sbom_secrets.parse_trivy_secrets(parsed, source=source, product=product, source_kind="image")
        del parsed
    except (SbomSourceError, sbom_secrets.SecretReportParseError, UnicodeDecodeError, json.JSONDecodeError) as e:
        if isinstance(e, json.JSONDecodeError):
            error = "trivy secret scan output is not valid JSON"
        elif isinstance(e, UnicodeDecodeError):
            error = "trivy secret scan output is not UTF-8"
        else:
            error = sbom_secrets.redact(str(e))
        findings = []
    except Exception as e:  # never let the secret scan break SBOM analysis
        logger.warning("SBOM secret scan for document %s failed: %s", doc_id, type(e).__name__)
        error = f"Secret scan failed: {type(e).__name__}"
        findings = []
    doc = db.get(models.SbomDocument, doc_id)
    if doc is None:
        return
    if error is not None:
        sbom_secrets.mark_error(doc, error)
    else:
        sbom_secrets.apply_secrets(doc, findings, ignored=sbom_secrets.ignored_fingerprints(db))
    db.commit()


def _run_analysis(doc_id: int) -> None:
    db = SessionLocal()
    try:
        doc = db.get(models.SbomDocument, doc_id)
        if doc is None:
            return
        doc.status = "analyzing"
        doc.error = None
        db.commit()
        _analyze_in_session(db, doc_id)
    finally:
        db.close()


def _analyze_in_session(db: Session, doc_id: int) -> None:
    doc = db.get(models.SbomDocument, doc_id)
    if doc is None:
        return
    components = sbom_service.document_components(doc)
    try:
        findings = sbom_vuln_service.analyze_components(components)
    except sbom_vuln_service.OsvUnavailableError as e:
        doc = db.get(models.SbomDocument, doc_id)
        if doc is not None:
            _fail(db, doc, str(e))
        return
    db.expire_all()
    doc = db.get(models.SbomDocument, doc_id)
    if doc is None:
        return
    sbom_service.apply_findings(doc, findings)
    doc.status = "ready"
    doc.error = None
    doc.analyzed_at = datetime.utcnow()
    db.commit()


def run_document_now(doc_id: int, regenerate: bool = False) -> Optional[bool]:
    """Synchronously (re)process one document in the calling thread — used by the
    full scan. ``regenerate``: re-run trivy for a registry image before analysis.
    Returns True when it ended ``ready``, False on error, None if skipped because a
    job for it is already in flight in this process."""
    with _inflight_lock:
        if doc_id in _inflight:
            return None
        _inflight.add(doc_id)
    try:
        if regenerate:
            _run_registry_scan(doc_id)
        else:
            _run_analysis(doc_id)
    except Exception:
        logger.exception("SBOM scan: document %s failed", doc_id)
    finally:
        with _inflight_lock:
            _inflight.discard(doc_id)
    db = SessionLocal()
    try:
        doc = db.get(models.SbomDocument, doc_id)
        return doc is not None and doc.status == "ready"
    finally:
        db.close()


def queue_document(db: Session, doc: models.SbomDocument) -> models.SbomDocument:
    """Re-run whatever a document needs: regenerate registry SBOMs that never
    produced components, otherwise re-run OSV analysis."""
    if is_inflight(doc.id):
        return doc
    if doc.source == "registry" and not doc.component_count and sbom_service.raw_file(doc) is None:
        doc.status = "pending"
        doc.error = None
        db.commit()
        submit_registry_scan(doc.id)
    else:
        doc.status = "analyzing"
        doc.error = None
        db.commit()
        submit_analysis(doc.id)
    return doc
