"""Append-only deploy history (install/upgrade/restart/uninstall) for installed apps.

``record_event`` never raises into callers: history is best-effort provenance and
must not break the lifecycle action it describes.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Mapping, Optional

from sqlalchemy.orm import Session

from app import models
from app.services import auth_service

logger = logging.getLogger(__name__)

VALID_VIAS = frozenset({"ui", "apppilot", "assistant", "mcp", "unknown"})

# component_type used by the routers -> AppDeployEvent.kind
_KIND_BY_COMPONENT_TYPE = {
    "components": "component",
    "common-bs": "common-bs",
    "gateway": "gateway",
    "databases-catalog": "database",
}


def kind_for_component_type(component_type: str) -> str:
    return _KIND_BY_COMPONENT_TYPE.get(component_type, "component")


def actor_from_request(request: Any, via: Optional[str] = None) -> Dict[str, str]:
    """Build an actor dict (actor, actor_role, via) from ``request.state`` set by authz_middleware.

    ``via`` resolution: explicit arg, else the apppilot role, else an ``X-WAIP-Via``
    header (assistant|mcp|ui), else ``mcp`` for ``wpat_`` service tokens, else ``ui``.
    """
    try:
        role = getattr(request.state, "role", None) or "unknown"
        actor = auth_service.get_actor_label(request) or "unknown"
        if via is None:
            if role == "apppilot":
                via = "apppilot"
            else:
                hdr = (request.headers.get("x-waip-via") or "").strip().lower()
                if hdr in VALID_VIAS:
                    via = hdr
                else:
                    token = auth_service.get_token_from_request(request) or ""
                    via = "mcp" if token.startswith(auth_service.SERVICE_TOKEN_PREFIX) else "ui"
        return {"actor": actor, "actor_role": role, "via": via}
    except Exception:  # pragma: no cover - defensive
        logger.warning("could not derive actor for app history", exc_info=True)
        return {"actor": "unknown", "actor_role": "unknown", "via": "unknown"}


def record_event(
    db: Session,
    *,
    app_name: str,
    kind: str,
    action: str,
    actor: Optional[Mapping[str, str]] = None,
    image_repo: Optional[str] = None,
    image_tag: Optional[str] = None,
    chart_version: Optional[str] = None,
) -> Optional[models.AppDeployEvent]:
    """Persist one history row. Logs and swallows every error."""
    try:
        actor = actor or {}
        event = models.AppDeployEvent(
            app_name=app_name,
            kind=kind,
            action=action,
            actor=actor.get("actor") or "unknown",
            actor_role=actor.get("actor_role") or "unknown",
            via=actor.get("via") or "unknown",
            image_repo=image_repo,
            image_tag=image_tag,
            chart_version=chart_version,
        )
        db.add(event)
        db.commit()
        return event
    except Exception:
        logger.warning("failed to record app history event %s/%s", app_name, action, exc_info=True)
        try:
            db.rollback()
        except Exception:
            pass
        return None


def record_install_event(
    db: Session,
    *,
    app_name: str,
    kind: str,
    action: str,
    actor: Optional[Mapping[str, str]],
    variables: Optional[Mapping[str, Any]],
    chart_version: Optional[str] = None,
) -> None:
    """record_event for install/upgrade, pulling IMAGE_REPOSITORY/IMAGE_TAG from install variables."""
    v = variables or {}
    repo = v.get("IMAGE_REPOSITORY")
    tag = v.get("IMAGE_TAG")
    record_event(
        db,
        app_name=app_name,
        kind=kind,
        action=action,
        actor=actor,
        image_repo=str(repo) if repo else None,
        image_tag=str(tag) if tag else None,
        chart_version=chart_version,
    )


def list_events(db: Session, app_name: str, limit: int = 50) -> List[models.AppDeployEvent]:
    return (
        db.query(models.AppDeployEvent)
        .filter(models.AppDeployEvent.app_name == app_name)
        .order_by(models.AppDeployEvent.created_at.desc(), models.AppDeployEvent.id.desc())
        .limit(limit)
        .all()
    )
