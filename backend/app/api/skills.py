"""Agent Skills API: upload/import, browse, and attach skills to Open WebUI.

Route ordering rule (same as api/mcp.py): every static path is declared before
the `/{name}` catch-alls, or `/marketplace/status` gets swallowed as a skill
named "marketplace".

Auth: the global authz_middleware already blocks non-GET for viewers, so writes
here are structurally admin-only without per-route dependencies. The `/agent/*`
subtree is the exception — it is called by the tool pushed into Open WebUI and
authenticates with that instance's own `wpat_` service token.
"""
from __future__ import annotations

import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models, schemas
from app.database import get_db
from app.services import auth_service, openwebui_bridge, skill_catalog, skill_marketplace

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/skills", tags=["skills"])

UPLOAD_CHUNK = 1024 * 1024

# staging_token -> provenance recorded when the bundle was staged. Only needed
# between a marketplace preview and its import; uploads default to "upload".
# Deliberately in-process: a staging dir is already process-local and short-lived,
# so a lost entry degrades to provenance defaulting, not a failed import.
_STAGED_SOURCES: dict[str, dict[str, Any]] = {}


def _staged_source(token: str) -> dict[str, Any]:
    return _STAGED_SOURCES.pop(token, {"source_type": "upload"})


# --- helpers --------------------------------------------------------------

def _principal_name(request: Request) -> Optional[str]:
    user = getattr(request.state, "user", None)
    if isinstance(user, dict):
        return user.get("preferred_username") or user.get("sub")
    return getattr(user, "username", None)


def _latest_entry(db: Session, name: str) -> Optional[models.SkillEntry]:
    rows = db.query(models.SkillEntry).filter(models.SkillEntry.name == name).all()
    if not rows:
        return None
    versions = {r.version: r for r in rows}
    return versions[skill_catalog.highest_semver(list(versions))]


def _attached_counts(db: Session) -> dict[str, int]:
    counts: dict[str, int] = {}
    for (skill_name,) in db.query(models.SkillAttachment.skill_name).all():
        counts[skill_name] = counts.get(skill_name, 0) + 1
    return counts


def _to_list_item(entry: models.SkillEntry, versions: List[str], attached: int) -> schemas.SkillListItem:
    overlay = entry.overlay_json or {}
    return schemas.SkillListItem(
        name=entry.name,
        description=entry.description,
        latest_version=entry.version,
        versions=versions,
        tags=list(entry.tags or []),
        source_type=entry.source_type,
        display_name=overlay.get("display_name"),
        attached_count=attached,
        published_by=entry.published_by,
        published_at=entry.published_at,
    )


def _attachments_for(db: Session, skill_name: str) -> list[dict[str, Any]]:
    rows = (
        db.query(models.SkillAttachment, models.OwuiInstance)
        .join(models.OwuiInstance, models.OwuiInstance.id == models.SkillAttachment.instance_id)
        .filter(models.SkillAttachment.skill_name == skill_name)
        .all()
    )
    out = []
    for att, inst in rows:
        try:
            resolved = skill_catalog.resolve_version(skill_name, att.pinned_version)
        except skill_catalog.SkillNotFound:
            resolved = None
        out.append(
            {
                "instance_id": inst.id,
                "instance_name": inst.name,
                "skill_name": skill_name,
                "pinned_version": att.pinned_version,
                "resolved_version": resolved,
                "enabled": att.enabled,
                "attached_by": att.attached_by,
                "attached_at": att.attached_at,
            }
        )
    return out


def _detail(db: Session, name: str) -> schemas.SkillDetail:
    entry = _latest_entry(db, name)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"no such skill: {name}")
    versions = skill_catalog.list_versions(name) or [entry.version]
    return schemas.SkillDetail(
        name=entry.name,
        description=entry.description,
        version=entry.version,
        latest_version=entry.version,
        versions=versions,
        frontmatter=entry.frontmatter_json or {},
        overlay=entry.overlay_json or {},
        tags=list(entry.tags or []),
        source_type=entry.source_type,
        source_repo_url=entry.source_repo_url,
        source_ref=entry.source_ref,
        source_path=entry.source_path,
        file_count=entry.file_count,
        total_bytes=entry.total_bytes,
        published_by=entry.published_by,
        published_at=entry.published_at,
        attachments=_attachments_for(db, name),
    )


def _bridge_token(request: Request) -> Optional[str]:
    token = auth_service.get_token_from_request(request)
    if token and token.startswith(auth_service.SERVICE_TOKEN_PREFIX):
        return token
    return None


def _instance_from_token(request: Request, db: Session) -> models.OwuiInstance:
    """Resolve which Open WebUI instance is calling, from its token alone.

    The instance is never taken from the request body or path, so one instance's
    token can't be used to read another instance's allowlist.
    """
    token = _bridge_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="a WeaverAI service token is required")
    st = (
        db.query(models.ServiceToken)
        .filter(models.ServiceToken.token_hash == auth_service.hash_token(token))
        .filter(models.ServiceToken.revoked_at.is_(None))
        .first()
    )
    inst = (
        db.query(models.OwuiInstance).filter(models.OwuiInstance.service_token_id == st.id).first()
        if st
        else None
    )
    if inst is None:
        raise HTTPException(status_code=403, detail="token is not bound to an Open WebUI instance")
    return inst


def _reject_bridge_token(request: Request, db: Session) -> None:
    """Keep a bridge token out of the human-facing surface.

    Its allowlist is enforced on /agent/*; without this it could read any skill
    through the admin GETs instead.
    """
    token = _bridge_token(request)
    if not token:
        return
    bound = (
        db.query(models.OwuiInstance)
        .join(models.ServiceToken, models.ServiceToken.id == models.OwuiInstance.service_token_id)
        .filter(models.ServiceToken.token_hash == auth_service.hash_token(token))
        .first()
    )
    if bound is not None:
        raise HTTPException(
            status_code=403,
            detail="Open WebUI bridge tokens may only use the /api/skills/agent endpoints",
        )


def _instance_out(db: Session, inst: models.OwuiInstance) -> schemas.OwuiInstanceOut:
    attached = (
        db.query(models.SkillAttachment)
        .filter(models.SkillAttachment.instance_id == inst.id)
        .count()
    )
    return schemas.OwuiInstanceOut(
        id=inst.id,
        name=inst.name,
        base_url=inst.base_url,
        namespace=inst.namespace,
        has_api_key=bool(inst.api_key_encrypted),
        tool_id=inst.tool_id,
        tool_synced_at=inst.tool_synced_at,
        last_error=inst.last_error,
        attached_count=attached,
    )


def _get_repo(db: Session, repo_id: int) -> models.SkillSourceRepo:
    repo = db.query(models.SkillSourceRepo).filter(models.SkillSourceRepo.id == repo_id).first()
    if repo is None:
        raise HTTPException(status_code=404, detail="no such marketplace source")
    return repo


def _marketplace_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, skill_marketplace.MarketplaceDisabledError):
        return HTTPException(status_code=503, detail=str(exc))
    if isinstance(exc, skill_marketplace.MarketplaceOfflineError):
        return HTTPException(status_code=503, detail=str(exc))
    return HTTPException(status_code=502, detail=str(exc))


# --- installed skills -----------------------------------------------------

@router.get("", response_model=List[schemas.SkillListItem])
def list_skills(
    request: Request,
    q: Optional[str] = Query(None, description="Substring match on name/description/tags"),
    tag: Optional[str] = Query(None),
    db: Session = Depends(get_db),
) -> List[schemas.SkillListItem]:
    _reject_bridge_token(request, db)
    counts = _attached_counts(db)
    by_name: dict[str, list[models.SkillEntry]] = {}
    for entry in db.query(models.SkillEntry).all():
        by_name.setdefault(entry.name, []).append(entry)

    out: List[schemas.SkillListItem] = []
    for name, entries in by_name.items():
        versions = sorted(
            (e.version for e in entries), key=lambda v: tuple(int(x) for x in v.split("."))
        )
        latest = next(e for e in entries if e.version == versions[-1])
        if tag and tag not in (latest.tags or []):
            continue
        if q:
            haystack = " ".join(
                [latest.name, latest.description or "", " ".join(latest.tags or [])]
            ).lower()
            if q.lower() not in haystack:
                continue
        out.append(_to_list_item(latest, versions, counts.get(name, 0)))
    return sorted(out, key=lambda s: s.name)


@router.post("/upload", response_model=schemas.SkillPreview)
async def upload_skill(file: UploadFile = File(...)) -> schemas.SkillPreview:
    """Stage an uploaded .tar.gz and return a preview. Nothing is published yet."""
    filename = file.filename or "skill.tar.gz"
    if not filename.endswith((".tar.gz", ".tgz", ".tar")):
        raise HTTPException(status_code=400, detail="expected a .tar.gz / .tgz / .tar bundle")

    tmp_path: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".tar.gz") as tmp:
            tmp_path = tmp.name
            written = 0
            while True:
                chunk = await file.read(UPLOAD_CHUNK)
                if not chunk:
                    break
                written += len(chunk)
                if written > skill_catalog.MAX_BUNDLE_BYTES:
                    raise HTTPException(
                        status_code=400,
                        detail=f"bundle exceeds {skill_catalog.MAX_BUNDLE_BYTES} bytes",
                    )
                tmp.write(chunk)

        token, info = skill_catalog.stage_from_tar(Path(tmp_path))
        preview = skill_catalog.build_preview(token, info, {"source_type": "upload"})
        return schemas.SkillPreview(**preview)
    except HTTPException:
        raise
    except (ValueError, OSError) as exc:
        logger.info("skill upload rejected: %s", exc)
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)


@router.post("/import", response_model=schemas.SkillDetail)
def import_skill(
    req: schemas.SkillImportRequest, request: Request, db: Session = Depends(get_db)
) -> schemas.SkillDetail:
    """Publish a previously staged bundle. Re-validated from disk, not from the preview."""
    try:
        staged_source = _staged_source(req.staging_token)
        entry = skill_catalog.import_staged(
            db,
            req.staging_token,
            name=req.name,
            version=req.version,
            overlay=req.overlay,
            publisher=_principal_name(request),
            source=staged_source,
        )
    except skill_catalog.SkillNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except IntegrityError:
        # Two concurrent imports of the same name@version: the unique index is
        # the real serialisation point, the existence check above only races.
        db.rollback()
        raise HTTPException(status_code=409, detail="that skill version already exists")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return _detail(db, entry.name)


# --- marketplace ----------------------------------------------------------

@router.get("/marketplace/status", response_model=schemas.SkillMarketplaceStatus)
async def marketplace_status(db: Session = Depends(get_db)) -> schemas.SkillMarketplaceStatus:
    """Always 200 — the UI uses this to choose between browse / offline / no-sources."""
    status = await skill_marketplace.marketplace_status(db)
    return schemas.SkillMarketplaceStatus(**status)


@router.get("/marketplace/repos", response_model=List[schemas.SkillSourceRepoOut])
def list_source_repos(db: Session = Depends(get_db)) -> List[models.SkillSourceRepo]:
    return db.query(models.SkillSourceRepo).order_by(models.SkillSourceRepo.id).all()


@router.post("/marketplace/repos", response_model=schemas.SkillSourceRepoOut)
def create_source_repo(
    req: schemas.SkillSourceRepoCreate, request: Request, db: Session = Depends(get_db)
) -> models.SkillSourceRepo:
    if req.provider not in skill_marketplace.PROVIDERS:
        raise HTTPException(
            status_code=400,
            detail=f"provider must be one of {sorted(skill_marketplace.PROVIDERS)}",
        )
    try:
        skill_marketplace.assert_source_url_allowed(req.repo_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if (
        db.query(models.SkillSourceRepo)
        .filter(models.SkillSourceRepo.repo_url == req.repo_url)
        .first()
    ):
        raise HTTPException(status_code=409, detail="that repo is already a source")

    repo = models.SkillSourceRepo(
        name=req.name,
        repo_url=req.repo_url.rstrip("/"),
        provider=req.provider,
        ref=req.ref or "main",
        subdir=req.subdir,
        enabled=True,
        curated=False,
        added_by=_principal_name(request),
    )
    db.add(repo)
    db.commit()
    db.refresh(repo)
    return repo


@router.patch("/marketplace/repos/{repo_id}", response_model=schemas.SkillSourceRepoOut)
def update_source_repo(
    repo_id: int, req: schemas.SkillSourceRepoUpdate, db: Session = Depends(get_db)
) -> models.SkillSourceRepo:
    repo = _get_repo(db, repo_id)
    for field in ("name", "ref", "subdir", "enabled"):
        value = getattr(req, field)
        if value is not None:
            setattr(repo, field, value)
    db.commit()
    db.refresh(repo)
    skill_marketplace.clear_cache()
    return repo


@router.delete("/marketplace/repos/{repo_id}")
def delete_source_repo(repo_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    repo = _get_repo(db, repo_id)
    if repo.curated:
        raise HTTPException(
            status_code=409,
            detail="curated sources are re-created at startup; disable it instead",
        )
    db.delete(repo)
    db.commit()
    skill_marketplace.clear_cache()
    return {"ok": True}


@router.get("/marketplace/repos/{repo_id}/skills", response_model=List[schemas.SkillMarketplaceEntry])
async def browse_source_repo(
    repo_id: int, refresh: bool = Query(False), db: Session = Depends(get_db)
) -> List[schemas.SkillMarketplaceEntry]:
    repo = _get_repo(db, repo_id)
    try:
        index = await skill_marketplace.fetch_repo_index(repo, refresh=refresh)
    except (
        skill_marketplace.MarketplaceDisabledError,
        skill_marketplace.MarketplaceOfflineError,
        skill_marketplace.MarketplaceError,
    ) as exc:
        repo.last_error = str(exc)
        db.commit()
        raise _marketplace_http_error(exc)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    repo.last_synced_at = datetime.now(timezone.utc)
    repo.last_error = None
    db.commit()

    installed = {
        e.name: e.version for e in db.query(models.SkillEntry).all()
    }
    return [
        schemas.SkillMarketplaceEntry(
            source_id=repo.id,
            path=item["path"],
            name=item["name"],
            description=item.get("description"),
            version=item.get("version"),
            tags=item.get("tags", []),
            installable=item.get("installable", False),
            reason=item.get("reason"),
            installed_version=installed.get(item["name"]),
        )
        for item in index
    ]


@router.post("/marketplace/preview", response_model=schemas.SkillPreview)
async def preview_marketplace_skill(
    req: schemas.SkillMarketplacePreviewRequest, db: Session = Depends(get_db)
) -> schemas.SkillPreview:
    """Fetch one skill from a source repo and stage it for review. Not published."""
    repo = _get_repo(db, req.source_id)
    try:
        token, info, source = await skill_marketplace.stage_repo_skill(repo, req.path)
    except (
        skill_marketplace.MarketplaceDisabledError,
        skill_marketplace.MarketplaceOfflineError,
        skill_marketplace.MarketplaceError,
    ) as exc:
        raise _marketplace_http_error(exc)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    _STAGED_SOURCES[token] = source
    return schemas.SkillPreview(**skill_catalog.build_preview(token, info, source))


# --- Open WebUI instances + attachments ----------------------------------

@router.get("/instances", response_model=List[schemas.OwuiInstanceOut])
def list_instances(db: Session = Depends(get_db)) -> List[schemas.OwuiInstanceOut]:
    return [
        _instance_out(db, inst)
        for inst in db.query(models.OwuiInstance).order_by(models.OwuiInstance.id).all()
    ]


@router.post("/instances", response_model=schemas.OwuiInstanceOut)
def upsert_instance(
    req: schemas.OwuiInstanceCreate, db: Session = Depends(get_db)
) -> schemas.OwuiInstanceOut:
    inst = db.query(models.OwuiInstance).filter(models.OwuiInstance.name == req.name).first()
    if inst is None:
        inst = models.OwuiInstance(name=req.name)
        db.add(inst)

    if req.base_url is not None:
        inst.base_url = req.base_url.rstrip("/") or None
    if req.namespace is not None:
        inst.namespace = req.namespace or None
    if req.api_key:
        try:
            inst.api_key_encrypted = openwebui_bridge.encrypt_api_key(req.api_key)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    db.commit()
    db.refresh(inst)
    return _instance_out(db, inst)


def _get_instance(db: Session, instance_id: int) -> models.OwuiInstance:
    inst = db.query(models.OwuiInstance).filter(models.OwuiInstance.id == instance_id).first()
    if inst is None:
        raise HTTPException(status_code=404, detail="no such Open WebUI instance")
    return inst


@router.post("/instances/{instance_id}/bootstrap-key", response_model=schemas.OwuiInstanceOut)
def bootstrap_instance_key(
    instance_id: int, req: schemas.OwuiBootstrapKeyRequest, db: Session = Depends(get_db)
) -> schemas.OwuiInstanceOut:
    """Mint an Open WebUI API key from admin credentials. Credentials are not stored."""
    inst = _get_instance(db, instance_id)
    try:
        key = openwebui_bridge.bootstrap_api_key(db, inst, req.email, req.password)
        inst.api_key_encrypted = openwebui_bridge.encrypt_api_key(key)
        db.commit()
    except openwebui_bridge.OwuiNotInstalled as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except openwebui_bridge.OwuiBridgeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db.refresh(inst)
    return _instance_out(db, inst)


@router.post("/instances/{instance_id}/sync-tool", response_model=schemas.OwuiInstanceOut)
def sync_instance_tool(instance_id: int, db: Session = Depends(get_db)) -> schemas.OwuiInstanceOut:
    inst = _get_instance(db, instance_id)
    try:
        openwebui_bridge.push_tool(db, inst)
    except openwebui_bridge.OwuiNotInstalled as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except openwebui_bridge.OwuiBridgeAuthError as exc:
        raise HTTPException(status_code=502 if inst.api_key_encrypted else 400, detail=str(exc))
    except openwebui_bridge.OwuiBridgeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    db.refresh(inst)
    return _instance_out(db, inst)


@router.delete("/instances/{instance_id}/tool", response_model=schemas.OwuiInstanceOut)
def delete_instance_tool(instance_id: int, db: Session = Depends(get_db)) -> schemas.OwuiInstanceOut:
    inst = _get_instance(db, instance_id)
    try:
        openwebui_bridge.remove_tool(db, inst)
    except openwebui_bridge.OwuiNotInstalled as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except openwebui_bridge.OwuiBridgeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    db.refresh(inst)
    return _instance_out(db, inst)


@router.get("/instances/{instance_id}/attachments", response_model=List[schemas.SkillAttachmentOut])
def list_instance_attachments(
    instance_id: int, db: Session = Depends(get_db)
) -> List[schemas.SkillAttachmentOut]:
    inst = _get_instance(db, instance_id)
    rows = (
        db.query(models.SkillAttachment)
        .filter(models.SkillAttachment.instance_id == inst.id)
        .all()
    )
    out = []
    for att in rows:
        try:
            resolved = skill_catalog.resolve_version(att.skill_name, att.pinned_version)
        except skill_catalog.SkillNotFound:
            resolved = None
        out.append(
            schemas.SkillAttachmentOut(
                instance_id=inst.id,
                instance_name=inst.name,
                skill_name=att.skill_name,
                pinned_version=att.pinned_version,
                resolved_version=resolved,
                enabled=att.enabled,
                attached_by=att.attached_by,
                attached_at=att.attached_at,
            )
        )
    return out


@router.post("/instances/{instance_id}/attachments", response_model=schemas.SkillAttachmentOut)
def attach_skill(
    instance_id: int,
    req: schemas.SkillAttachRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> schemas.SkillAttachmentOut:
    """Add a skill to this instance's allowlist, pushing the bridge tool if needed."""
    inst = _get_instance(db, instance_id)
    entry = _latest_entry(db, req.skill_name)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"no such skill: {req.skill_name}")
    if req.pinned_version and req.pinned_version not in skill_catalog.list_versions(req.skill_name):
        raise HTTPException(status_code=400, detail=f"no such version: {req.pinned_version}")

    att = (
        db.query(models.SkillAttachment)
        .filter(
            models.SkillAttachment.instance_id == inst.id,
            models.SkillAttachment.skill_name == req.skill_name,
        )
        .first()
    )
    if att is None:
        att = models.SkillAttachment(
            instance_id=inst.id,
            skill_name=req.skill_name,
            attached_by=_principal_name(request),
        )
        db.add(att)
    att.pinned_version = req.pinned_version
    att.enabled = True
    db.commit()
    db.refresh(att)

    # The tool reads the allowlist live, so it only needs pushing the first time.
    if inst.tool_synced_at is None:
        try:
            openwebui_bridge.push_tool(db, inst)
        except openwebui_bridge.OwuiBridgeError as exc:
            logger.warning("attach succeeded but the Open WebUI tool push failed: %s", exc)

    resolved = skill_catalog.resolve_version(req.skill_name, att.pinned_version)
    return schemas.SkillAttachmentOut(
        instance_id=inst.id,
        instance_name=inst.name,
        skill_name=att.skill_name,
        pinned_version=att.pinned_version,
        resolved_version=resolved,
        enabled=att.enabled,
        attached_by=att.attached_by,
        attached_at=att.attached_at,
    )


@router.delete("/instances/{instance_id}/attachments/{skill_name}")
def detach_skill(
    instance_id: int, skill_name: str, db: Session = Depends(get_db)
) -> dict[str, Any]:
    inst = _get_instance(db, instance_id)
    att = (
        db.query(models.SkillAttachment)
        .filter(
            models.SkillAttachment.instance_id == inst.id,
            models.SkillAttachment.skill_name == skill_name,
        )
        .first()
    )
    if att is None:
        raise HTTPException(status_code=404, detail="that skill is not attached")
    db.delete(att)
    db.commit()
    return {"ok": True}


@router.get("/bridge/status", response_model=schemas.SkillBridgeStatus)
def bridge_status(db: Session = Depends(get_db)) -> schemas.SkillBridgeStatus:
    """Never errors when Open WebUI is absent — the UI needs a disabled state, not a toast."""
    installed = openwebui_bridge.owui_components(db)
    instances = db.query(models.OwuiInstance).order_by(models.OwuiInstance.id).all()
    return schemas.SkillBridgeStatus(
        owui_installed=bool(installed),
        instances=[_instance_out(db, inst) for inst in instances],
    )


# --- agent-facing (called by the pushed Open WebUI tool) ------------------

@router.get("/agent/list", response_model=schemas.AgentSkillList)
def agent_list_skills(request: Request, db: Session = Depends(get_db)) -> schemas.AgentSkillList:
    inst = _instance_from_token(request, db)
    rows = (
        db.query(models.SkillAttachment)
        .filter(
            models.SkillAttachment.instance_id == inst.id,
            models.SkillAttachment.enabled.is_(True),
        )
        .all()
    )
    skills = []
    for att in rows:
        entry = _latest_entry(db, att.skill_name)
        if entry is None or entry.status != "ready":
            continue
        try:
            version = skill_catalog.resolve_version(att.skill_name, att.pinned_version)
        except skill_catalog.SkillNotFound:
            continue
        skills.append(
            schemas.AgentSkillListItem(
                name=att.skill_name, version=version, description=entry.description
            )
        )
    return schemas.AgentSkillList(skills=sorted(skills, key=lambda s: s.name))


def _agent_attachment(
    request: Request, db: Session, name: str
) -> tuple[models.OwuiInstance, models.SkillAttachment]:
    """Resolve the caller and assert this skill is on its allowlist.

    Enforced on every agent call, not just the listing, so guessing a name gets
    a 404 rather than access.
    """
    inst = _instance_from_token(request, db)
    att = (
        db.query(models.SkillAttachment)
        .filter(
            models.SkillAttachment.instance_id == inst.id,
            models.SkillAttachment.skill_name == name,
            models.SkillAttachment.enabled.is_(True),
        )
        .first()
    )
    if att is None:
        raise HTTPException(status_code=404, detail=f"no skill named {name} is available here")
    return inst, att


@router.get("/agent/{name}", response_model=schemas.AgentSkillDetail)
def agent_get_skill(
    name: str,
    request: Request,
    version: Optional[str] = Query(None),
    db: Session = Depends(get_db),
) -> schemas.AgentSkillDetail:
    _, att = _agent_attachment(request, db, name)
    entry = _latest_entry(db, name)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"no such skill: {name}")
    try:
        resolved = skill_catalog.resolve_version(name, version or att.pinned_version)
        content, truncated = skill_catalog.read_skill_md(name, resolved)
        files = [
            schemas.SkillFileEntry(**f)
            for f in skill_catalog.list_file_tree(name, resolved)
            if not f["is_dir"]
        ]
    except skill_catalog.SkillNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return schemas.AgentSkillDetail(
        name=name,
        version=resolved,
        description=entry.description,
        skill_md=content,
        truncated=truncated,
        files=files,
    )


@router.get("/agent/{name}/file", response_model=schemas.SkillFileContent)
def agent_read_skill_file(
    name: str,
    request: Request,
    path: str = Query(..., description="Path relative to the skill directory"),
    version: Optional[str] = Query(None),
    db: Session = Depends(get_db),
) -> schemas.SkillFileContent:
    _, att = _agent_attachment(request, db, name)
    try:
        resolved = skill_catalog.resolve_version(name, version or att.pinned_version)
        return schemas.SkillFileContent(**skill_catalog.read_skill_file(name, path, resolved))
    except skill_catalog.SkillNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# --- per-skill (must stay last: /{name} would swallow the static paths) ---

@router.get("/{name}/versions", response_model=List[schemas.SkillVersionItem])
def list_skill_versions(
    name: str, request: Request, db: Session = Depends(get_db)
) -> List[schemas.SkillVersionItem]:
    _reject_bridge_token(request, db)
    rows = db.query(models.SkillEntry).filter(models.SkillEntry.name == name).all()
    if not rows:
        raise HTTPException(status_code=404, detail=f"no such skill: {name}")
    return sorted(
        (schemas.SkillVersionItem.model_validate(r) for r in rows),
        key=lambda v: tuple(int(x) for x in v.version.split(".")),
        reverse=True,
    )


@router.get("/{name}/tree", response_model=List[schemas.SkillFileEntry])
def get_skill_tree(
    name: str,
    request: Request,
    version: Optional[str] = Query(None),
    db: Session = Depends(get_db),
) -> List[schemas.SkillFileEntry]:
    _reject_bridge_token(request, db)
    try:
        resolved = skill_catalog.resolve_version(name, version)
        return [schemas.SkillFileEntry(**f) for f in skill_catalog.list_file_tree(name, resolved)]
    except skill_catalog.SkillNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/{name}/file", response_model=schemas.SkillFileContent)
def get_skill_file(
    name: str,
    request: Request,
    path: str = Query(...),
    version: Optional[str] = Query(None),
    db: Session = Depends(get_db),
) -> schemas.SkillFileContent:
    _reject_bridge_token(request, db)
    try:
        resolved = skill_catalog.resolve_version(name, version)
        return schemas.SkillFileContent(**skill_catalog.read_skill_file(name, path, resolved))
    except skill_catalog.SkillNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/{name}", response_model=schemas.SkillDetail)
def get_skill(name: str, request: Request, db: Session = Depends(get_db)) -> schemas.SkillDetail:
    _reject_bridge_token(request, db)
    return _detail(db, name)


@router.patch("/{name}", response_model=schemas.SkillDetail)
def update_skill_overlay(
    name: str, req: schemas.SkillOverlayUpdate, db: Session = Depends(get_db)
) -> schemas.SkillDetail:
    """Edit the WeaverAI overlay (tags, roles, approval) on the latest version."""
    entry = _latest_entry(db, name)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"no such skill: {name}")
    try:
        overlay = skill_catalog.validate_overlay({**(entry.overlay_json or {}), **req.overlay})
        skill_catalog.write_overlay(name, entry.version, overlay)
    except skill_catalog.SkillNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    entry.overlay_json = overlay
    entry.tags = overlay.get("tags", [])
    db.commit()
    return _detail(db, name)


@router.delete("/{name}")
def delete_skill(name: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = db.query(models.SkillEntry).filter(models.SkillEntry.name == name).all()
    if not rows:
        raise HTTPException(status_code=404, detail=f"no such skill: {name}")
    attached = (
        db.query(models.SkillAttachment).filter(models.SkillAttachment.skill_name == name).count()
    )
    if attached:
        raise HTTPException(
            status_code=409,
            detail=f"{name} is attached to {attached} Open WebUI instance(s); detach it first",
        )
    for row in rows:
        db.delete(row)
    # Best-effort cleanup of any Platform Assistant allowlist grant for this
    # skill -- unlike SkillAttachment above, never blocks the delete on it: a
    # stale assistant grant is lower-stakes than breaking a live OWUI
    # attachment. See app/services/assistant_tools.py's skills-allowlist
    # enforcement (AssistantSkillEnablement).
    try:
        db.query(models.AssistantSkillEnablement).filter(
            models.AssistantSkillEnablement.skill_name == name,
        ).delete(synchronize_session=False)
    except Exception:
        logger.warning("skills: failed to clean up AssistantSkillEnablement for deleted skill %r", name)
    db.commit()
    skill_catalog.delete_skill(name)
    return {"ok": True, "removed_versions": [r.version for r in rows]}


@router.delete("/{name}/{version}")
def delete_skill_version(name: str, version: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    entry = (
        db.query(models.SkillEntry)
        .filter(models.SkillEntry.name == name, models.SkillEntry.version == version)
        .first()
    )
    if entry is None:
        raise HTTPException(status_code=404, detail=f"no such skill version: {name}@{version}")

    pinned = (
        db.query(models.SkillAttachment)
        .filter(
            models.SkillAttachment.skill_name == name,
            models.SkillAttachment.pinned_version == version,
        )
        .count()
    )
    remaining = [v for v in skill_catalog.list_versions(name) if v != version]
    attached_any = (
        db.query(models.SkillAttachment).filter(models.SkillAttachment.skill_name == name).count()
    )
    if pinned:
        raise HTTPException(
            status_code=409, detail=f"{name}@{version} is pinned by {pinned} attachment(s)"
        )
    if not remaining and attached_any:
        raise HTTPException(
            status_code=409,
            detail=f"{name} is still attached; detach it before removing its last version",
        )

    db.delete(entry)
    db.commit()
    skill_catalog.delete_version(name, version)
    return {
        "ok": True,
        "removed_entry": not remaining,
        "new_latest": skill_catalog.highest_semver(remaining) if remaining else None,
    }
