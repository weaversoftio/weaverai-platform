from __future__ import annotations

import asyncio
import logging
import threading
from typing import List, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app import models, schemas
from app.catalog_paths import get_mcp_catalog_root
from app.database import SessionLocal, get_db
from app.services import mcp_catalog, mcp_introspect, mcp_registry_client

logger = logging.getLogger(__name__)

# Captured at import time so `_introspect_sync` always gets a genuine OS thread —
# tests monkeypatch `threading.Thread` module-wide to run the install background
# worker inline (see conftest's `mcp_sync_background`), which would otherwise make
# the introspection bridge below execute on whatever thread is already running an
# event loop and hit "cannot nest event loops" again.
_RealThread = threading.Thread

router = APIRouter(prefix="/api/mcp", tags=["mcp-store"])


def _entry_versions(db: Session, name: str) -> list[str]:
    rows = db.query(models.McpEntry.version).filter(models.McpEntry.name == name).all()
    return [r[0] for r in rows]


class _VersionExists(Exception):
    """Raised by the internal publish helpers when name+version is already published."""


def _do_publish(db: Session, name: str, version: str, manifest_in: dict) -> None:
    """Validate + persist an image-kind (http/stdio) entry. Raises ValueError/_VersionExists."""
    manifest = mcp_catalog.validate_manifest(manifest_in)
    if manifest["kind"] not in ("http", "stdio"):
        raise ValueError("kind must be http or stdio; use publish-external for kind=external")
    mcp_catalog.validate_name(name)
    mcp_catalog.validate_semver(version)

    if db.query(models.McpEntry).filter_by(name=name, version=version).first():
        raise _VersionExists()

    db.add(models.McpEntry(
        name=name, version=version, kind=manifest["kind"],
        transport=manifest["transport"], image=manifest.get("image"),
        command=manifest.get("command"), manifest_json=manifest,
        tags=manifest.get("tags", []),
    ))
    db.commit()

    mcp_catalog.write_catalog_entry(name, version, manifest)
    _mark_upgrade_if_installed(db, name)


def _do_publish_external(
    db: Session, name: str, version: str, upstream_url: str,
    upstream_secret_ref: str | None, upstream_auth_header: str | None, manifest_in: dict,
) -> None:
    """Validate + persist a kind=external entry. Raises ValueError/_VersionExists."""
    manifest_in = dict(manifest_in or {})
    manifest_in.update({
        "kind": "external",
        "transport": manifest_in.get("transport") or "sse",
        "upstream_url": upstream_url,
    })
    if upstream_secret_ref:
        manifest_in["upstream_auth"] = {
            "secret_ref": upstream_secret_ref,
            "header": upstream_auth_header or "Authorization",
        }
    manifest = mcp_catalog.validate_manifest(manifest_in)
    mcp_catalog.validate_name(name)
    mcp_catalog.validate_semver(version)

    if db.query(models.McpEntry).filter_by(name=name, version=version).first():
        raise _VersionExists()

    db.add(models.McpEntry(
        name=name, version=version, kind="external", transport=manifest["transport"],
        upstream_url=upstream_url, upstream_secret_ref=upstream_secret_ref,
        manifest_json=manifest, tags=manifest.get("tags", []),
    ))
    db.commit()
    mcp_catalog.write_catalog_entry(name, version, manifest)
    _mark_upgrade_if_installed(db, name)


@router.post("/publish", response_model=schemas.McpEntryDetail)
def publish(req: schemas.McpPublishRequest, db: Session = Depends(get_db)):
    try:
        _do_publish(db, req.name, req.version, req.manifest)
    except _VersionExists:
        raise HTTPException(status_code=409, detail="version already published")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _entry_detail(db, req.name)


@router.post("/publish-external", response_model=schemas.McpEntryDetail)
def publish_external(req: schemas.McpPublishExternalRequest, db: Session = Depends(get_db)):
    try:
        _do_publish_external(
            db, req.name, req.version, req.upstream_url,
            req.upstream_secret_ref, req.upstream_auth_header, req.manifest,
        )
    except _VersionExists:
        raise HTTPException(status_code=409, detail="version already published")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _entry_detail(db, req.name)


@router.get("", response_model=List[schemas.McpEntryListItem])
def list_entries(db: Session = Depends(get_db)):
    out: dict[str, schemas.McpEntryListItem] = {}
    for e in db.query(models.McpEntry).all():
        cur = out.get(e.name)
        if cur is None or mcp_catalog._semver_tuple(e.version) > mcp_catalog._semver_tuple(cur.latest_version):
            inst = db.query(models.McpInstall).filter_by(entry_name=e.name).first()
            out[e.name] = schemas.McpEntryListItem(
                name=e.name, latest_version=e.version, kind=e.kind, transport=e.transport,
                tags=e.tags or [], public=bool((e.manifest_json or {}).get("public", False)),
                has_install=inst is not None,
            )
    return list(out.values())


@router.get("/installed", response_model=List[schemas.McpInstallStatus])
def installed(request: Request, db: Session = Depends(get_db)):
    out: list[schemas.McpInstallStatus] = []
    for inst in db.query(models.McpInstall).all():
        tools = [
            {"tool_name": t.tool_name, "description": t.description, "schema": t.schema_json}
            for t in db.query(models.McpTool).filter_by(install_id=inst.id).all()
        ]
        out.append(schemas.McpInstallStatus(
            entry_name=inst.entry_name, version=inst.version, namespace=inst.namespace,
            status=inst.status, proxy_url=_proxy_url(request, inst.entry_name),
            upgrade_available=inst.upgrade_available, tools=tools,
        ))
    return out


def _safe_http_url(url: object) -> Optional[str]:
    """Only pass through http(s) URLs. The MCP registry is an open, anyone-can-publish
    index, so `repository`/`websiteUrl` fields are untrusted input rendered as clickable
    links in the UI — reject `javascript:`/`data:`/other schemes that could execute in
    the app's origin when clicked."""
    if not isinstance(url, str):
        return None
    if url.strip().lower().startswith(("http://", "https://")):
        return url
    return None


def _to_registry_server_schema(server: dict, existing_names: set[str]) -> schemas.McpRegistryServer:
    base_name = mcp_registry_client.derive_entry_name(server.get("name", ""))
    options = mcp_registry_client.map_server_to_install_options(server)
    repo = server.get("repository") or {}
    return schemas.McpRegistryServer(
        server_name=server.get("name", ""),
        description=server.get("description"),
        version=server.get("version"),
        repository_url=_safe_http_url(repo.get("url")),
        website_url=_safe_http_url(server.get("websiteUrl")),
        suggested_name=mcp_registry_client.unique_entry_name(base_name, existing_names),
        options=[
            schemas.McpRegistryInstallOption(
                source_type=o["source_type"], transport=o.get("transport"),
                installable=o["installable"], reason=o.get("reason"),
            )
            for o in options
        ],
    )


@router.get("/registry/search", response_model=schemas.McpRegistrySearchResponse)
async def registry_search(q: str | None = None, cursor: str | None = None, db: Session = Depends(get_db)):
    try:
        data = await mcp_registry_client.search_servers(search=q, cursor=cursor)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"registry unavailable: {e}")

    existing_names = {n for (n,) in db.query(models.McpEntry.name).distinct().all()}
    servers = [_to_registry_server_schema(s, existing_names) for s in data["servers"]]
    return schemas.McpRegistrySearchResponse(servers=servers, next_cursor=data.get("next_cursor"))


@router.get("/registry/servers/{server_name:path}", response_model=schemas.McpRegistryServer)
async def registry_get_server(server_name: str, version: str | None = None, db: Session = Depends(get_db)):
    try:
        server = await mcp_registry_client.get_server(server_name, version)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail="server not found")
        raise HTTPException(status_code=502, detail=f"registry error: {e}")
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"registry unavailable: {e}")

    existing_names = {n for (n,) in db.query(models.McpEntry.name).distinct().all()}
    return _to_registry_server_schema(server, existing_names)


@router.post("/registry/import", response_model=schemas.McpEntryDetail)
async def registry_import(req: schemas.McpRegistryImportRequest, db: Session = Depends(get_db)):
    try:
        server = await mcp_registry_client.get_server(req.server_name, req.version)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail="server not found")
        raise HTTPException(status_code=502, detail=f"registry error: {e}")
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"registry unavailable: {e}")

    options = mcp_registry_client.map_server_to_install_options(server)
    if req.option_index < 0 or req.option_index >= len(options):
        raise HTTPException(status_code=400, detail="invalid option_index")
    option = options[req.option_index]
    if not option["installable"]:
        raise HTTPException(status_code=400, detail=option.get("reason") or "option not installable")

    existing_names = {n for (n,) in db.query(models.McpEntry.name).distinct().all()}
    base_name = req.name or mcp_registry_client.derive_entry_name(server.get("name", ""))
    name = base_name if req.name else mcp_registry_client.unique_entry_name(base_name, existing_names)
    version = mcp_registry_client.coerce_version(server.get("version"))

    payload = option["publish_payload"] or {}
    manifest = dict(payload.get("manifest") or {})
    manifest["tags"] = list(manifest.get("tags", [])) + ["registry-import"]

    try:
        if option["publish_kind"] == "external":
            _do_publish_external(db, name, version, payload["upstream_url"], None, None, manifest)
        else:
            _do_publish(db, name, version, manifest)
    except _VersionExists:
        raise HTTPException(status_code=409, detail=f"{name}@{version} already published")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Stash registry provenance now that the row exists (validate_manifest only
    # keeps known keys, so this can't ride through _do_publish's manifest arg).
    entry_row = db.query(models.McpEntry).filter_by(name=name, version=version).first()
    if entry_row is not None:
        entry_row.manifest_json = {
            **(entry_row.manifest_json or {}),
            "registry_server_name": server.get("name"),
            "registry_version": server.get("version"),
        }
        db.commit()

    if req.auto_install:
        _start_install(db, name)

    return _entry_detail(db, name)


_LOGO_EXTENSIONS = [
    ("svg", "image/svg+xml"),
    ("png", "image/png"),
    ("jpg", "image/jpeg"),
    ("jpeg", "image/jpeg"),
]


@router.get("/{name}/logo")
def get_logo(name: str):
    entry_dir = get_mcp_catalog_root() / name
    for ext, media in _LOGO_EXTENSIONS:
        candidate = entry_dir / f"logo.{ext}"
        if candidate.is_file():
            return FileResponse(str(candidate), media_type=media)
    raise HTTPException(status_code=404, detail="no logo")


@router.get("/{name}/audit")
def get_audit(name: str, limit: int = 100, db: Session = Depends(get_db)):
    capped = max(1, min(int(limit), 500))
    rows = (
        db.query(models.McpAuditLog)
        .filter_by(entry_name=name)
        .order_by(models.McpAuditLog.at.desc())
        .limit(capped)
        .all()
    )
    return [
        {"at": r.at, "caller": r.caller, "tool": r.tool,
         "status_code": r.status_code, "latency_ms": r.latency_ms}
        for r in rows
    ]


@router.get("/{name}/versions")
def list_versions(name: str, db: Session = Depends(get_db)):
    rows = (
        db.query(models.McpEntry)
        .filter_by(name=name)
        .order_by(models.McpEntry.published_at.desc(), models.McpEntry.id.desc())
        .all()
    )
    if not rows:
        raise HTTPException(status_code=404, detail="entry not found")
    return [
        {"version": r.version, "published_at": r.published_at,
         "published_by": r.published_by, "kind": r.kind}
        for r in rows
    ]


@router.delete("/{name}/{version}")
def delete_version(name: str, version: str, db: Session = Depends(get_db)):
    row = db.query(models.McpEntry).filter_by(name=name, version=version).first()
    if not row:
        raise HTTPException(status_code=404, detail="version not found")

    inst = db.query(models.McpInstall).filter_by(entry_name=name).first()
    if inst and inst.version == version:
        raise HTTPException(status_code=409, detail="version is currently installed")

    db.delete(row)
    db.commit()

    remaining = _entry_versions(db, name)
    if not remaining:
        mcp_catalog.delete_catalog_entry(name)
        return {"ok": True, "removed_entry": True}

    new_latest = mcp_catalog.highest_semver(remaining)
    new_top = db.query(models.McpEntry).filter_by(name=name, version=new_latest).first()
    if new_top is not None:
        mcp_catalog.write_catalog_entry(name, new_latest, new_top.manifest_json or {})
    return {"ok": True, "new_latest": new_latest}


@router.get("/{name}", response_model=schemas.McpEntryDetail)
def get_entry(name: str, db: Session = Depends(get_db)):
    return _entry_detail(db, name)


def _entry_detail(db: Session, name: str) -> schemas.McpEntryDetail:
    versions = _entry_versions(db, name)
    if not versions:
        raise HTTPException(status_code=404, detail="entry not found")
    latest = mcp_catalog.highest_semver(versions)
    e = db.query(models.McpEntry).filter_by(name=name, version=latest).first()
    if e is None:
        raise HTTPException(status_code=404, detail="entry not found")
    inst = db.query(models.McpInstall).filter_by(entry_name=name).first()
    tools: list[dict] = []
    install_payload: dict | None = None
    if inst:
        install_payload = {"version": inst.version, "status": inst.status,
                           "upgrade_available": inst.upgrade_available}
        tools = [
            {"tool_name": t.tool_name, "description": t.description, "schema": t.schema_json}
            for t in db.query(models.McpTool).filter_by(install_id=inst.id).all()
        ]
    return schemas.McpEntryDetail(
        name=name, version=latest, latest_version=latest,
        versions=sorted(versions, key=mcp_catalog._semver_tuple),
        kind=e.kind, transport=e.transport, manifest=e.manifest_json or {},
        install=install_payload, tools=tools,
    )


def _proxy_url(request: Request, name: str) -> str:
    base = str(request.base_url).rstrip("/")
    return f"{base}/api/mcp-proxy/{name}/"


def _mark_upgrade_if_installed(db: Session, name: str) -> None:
    inst = db.query(models.McpInstall).filter_by(entry_name=name).first()
    if not inst:
        return
    versions = _entry_versions(db, name)
    latest = mcp_catalog.highest_semver(versions)
    if mcp_catalog._semver_tuple(latest) > mcp_catalog._semver_tuple(inst.version):
        inst.upgrade_available = True
        db.commit()


def _introspect_sync(db: Session, inst: models.McpInstall, target: str, transport: str) -> None:
    """Run the async introspection helper to completion, blocking the caller.

    Always dispatched onto a dedicated real thread: `asyncio.run()` can't be
    called while a loop is already running on the current thread (e.g. this is
    reached from an async route), and a second `asyncio.new_event_loop()` on
    that *same* thread hits the identical "already running" restriction — the
    check is thread-global, not per-loop-instance. A genuinely separate OS
    thread sidesteps that entirely.
    """
    errors: list[BaseException] = []

    def _runner() -> None:
        try:
            asyncio.run(mcp_introspect.introspect_and_cache(db, inst, target, transport))
        except BaseException as e:
            errors.append(e)

    t = _RealThread(target=_runner)
    t.start()
    t.join()
    if errors:
        raise errors[0]


def _finalize_install(db: Session, inst: models.McpInstall, entry: models.McpEntry, manifest: dict) -> None:
    """Introspect tools for a just-installed entry (best-effort; failures are recorded, not raised)."""
    if not manifest.get("tools_introspect", True):
        return
    target = mcp_introspect.resolve_target(inst.service_url if entry.kind != "external" else entry.upstream_url, entry.kind)
    try:
        _introspect_sync(db, inst, target, manifest.get("transport", "http"))
    except Exception as e:
        inst.introspect_error = str(e)
        db.commit()


def _run_image_install_async(name: str, version: str, manifest: dict) -> None:
    """Background worker: run the cluster install, then flip McpInstall status. Own DB session."""
    db = SessionLocal()
    try:
        inst = db.query(models.McpInstall).filter_by(entry_name=name).first()
        if inst is None:
            return
        try:
            service_url, status = mcp_catalog.dispatch_install(db, name, version, manifest)
        except Exception as e:
            logger.exception("MCP install failed for %s", name)
            inst.status = "failed"
            inst.introspect_error = f"install failed: {e}"
            db.commit()
            return

        inst.service_url = service_url
        inst.status = status
        db.commit()

        entry = db.query(models.McpEntry).filter_by(name=name, version=version).first()
        if entry is not None:
            _finalize_install(db, inst, entry, manifest)
    finally:
        db.close()


def _start_install(db: Session, name: str) -> models.McpInstall:
    """Kick off an install of the latest published version (or return the in-flight one).

    External kind: synchronous, no cluster deploy. Image kinds: flips status to
    "installing" and continues on a background thread — reused by both the
    `/install` route and registry-import's `auto_install`.
    """
    versions = _entry_versions(db, name)
    if not versions:
        raise HTTPException(status_code=404, detail="entry not found")
    latest = mcp_catalog.highest_semver(versions)
    entry = db.query(models.McpEntry).filter_by(name=name, version=latest).first()
    if entry is None:
        raise HTTPException(status_code=404, detail="entry not found")
    manifest = entry.manifest_json or {}

    inst = db.query(models.McpInstall).filter_by(entry_name=name).first()
    if inst and inst.status == "installing":
        return inst  # already in flight — don't kick off a second concurrent install

    if manifest.get("kind") == "external":
        try:
            service_url, status = mcp_catalog.dispatch_install(db, name, latest, manifest)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"install failed: {e}")
    else:
        service_url, status = None, "installing"

    if inst:
        inst.version = latest; inst.service_url = service_url
        inst.status = status; inst.upgrade_available = False; inst.introspect_error = None
    else:
        inst = models.McpInstall(
            entry_name=name, version=latest, namespace=mcp_catalog.MCP_NAMESPACE,
            service_url=service_url, status=status,
        )
        db.add(inst)
    db.commit()

    if manifest.get("kind") == "external":
        _finalize_install(db, inst, entry, manifest)
    else:
        threading.Thread(
            target=_run_image_install_async, args=(name, latest, manifest), daemon=True,
        ).start()
    return inst


@router.post("/{name}/install", response_model=schemas.McpInstallStatus)
def install(name: str, request: Request, db: Session = Depends(get_db)):
    inst = _start_install(db, name)
    tools = [
        {"tool_name": t.tool_name, "description": t.description, "schema": t.schema_json}
        for t in db.query(models.McpTool).filter_by(install_id=inst.id).all()
    ]
    return schemas.McpInstallStatus(
        entry_name=name, version=inst.version, namespace=inst.namespace, status=inst.status,
        proxy_url=_proxy_url(request, name), upgrade_available=inst.upgrade_available, tools=tools,
    )


@router.get("/{name}/tools")
def get_tools(name: str, db: Session = Depends(get_db)):
    inst = db.query(models.McpInstall).filter_by(entry_name=name).first()
    if not inst:
        raise HTTPException(status_code=404, detail="not installed")
    return [
        {"tool_name": t.tool_name, "description": t.description, "schema": t.schema_json}
        for t in db.query(models.McpTool).filter_by(install_id=inst.id).all()
    ]


@router.post("/{name}/refresh-tools")
def refresh_tools(name: str, db: Session = Depends(get_db)):
    inst = db.query(models.McpInstall).filter_by(entry_name=name).first()
    if not inst:
        raise HTTPException(status_code=404, detail="not installed")
    entry = db.query(models.McpEntry).filter_by(name=name, version=inst.version).first()
    if entry is None:
        raise HTTPException(status_code=404, detail="entry not found")
    if entry.kind != "external" and not inst.service_url:
        raise HTTPException(status_code=503, detail="service URL not set")
    target = mcp_introspect.resolve_target(inst.service_url if entry.kind != "external" else entry.upstream_url, entry.kind)
    _introspect_sync(db, inst, target, entry.transport)
    return {"ok": True, "count": db.query(models.McpTool).filter_by(install_id=inst.id).count()}


@router.post("/{name}/uninstall")
def uninstall(name: str, db: Session = Depends(get_db)):
    inst = db.query(models.McpInstall).filter_by(entry_name=name).first()
    if not inst:
        raise HTTPException(status_code=404, detail="not installed")

    entry = db.query(models.McpEntry).filter_by(name=name, version=inst.version).first()
    manifest = (entry.manifest_json if entry else None) or {}
    try:
        mcp_catalog.dispatch_uninstall(db, name, manifest)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"uninstall failed: {e}")

    db.query(models.McpTool).filter_by(install_id=inst.id).delete()
    db.delete(inst); db.commit()
    return {"ok": True}
