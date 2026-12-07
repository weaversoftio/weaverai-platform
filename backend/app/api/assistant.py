"""Platform Assistant API: admin-only floating chat widget backed by the
platform's own LiteLLM gateway, with tool-calling parity against the `mcp/`
(waip-mcp) tool catalog, gated behind explicit human approval for mutating
tool calls. See `app/services/assistant_service.py` for the orchestration
loop and `app/services/assistant_tools.py` for the tool catalog + risk
classification this router's routes ultimately drive.
"""
import asyncio
import json
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Dict, List

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app import models, schemas
from app.api import auth as auth_api
from app.config import settings
from app.database import SessionLocal, get_db
from app.services import assistant_tool_domains, assistant_tools, assistant_service, auth_service, litellm_client, registry_credentials_service
from app.services.auth_service import get_token_from_request
from app.services.mcp_catalog import highest_semver

logger = logging.getLogger(__name__)


def require_admin(request: Request) -> None:
    """The only authorization gate for this feature (the router is deliberately
    NOT in main.py's viewer_allowed_prefixes, so non-admins already 403 at the
    RBAC middleware before reaching here) -- kept as an explicit per-route
    dependency anyway, for defense in depth, matching
    app/api/management.py::require_admin.
    """
    if getattr(request.state, "role", None) != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required")


router = APIRouter(prefix="/api/assistant", tags=["assistant"], dependencies=[Depends(require_admin)])


# --- models / settings ---------------------------------------------------------


@router.get("/models", response_model=schemas.AssistantModelsResponse)
async def list_models(db: Session = Depends(get_db)) -> schemas.AssistantModelsResponse:
    models_list = await litellm_client.list_models(db)
    if models_list is None:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="LiteLLM gateway is unavailable or not installed",
        )
    return schemas.AssistantModelsResponse(models=models_list)


def _settings_to_response(row: models.AssistantSettings) -> schemas.AssistantSettingsResponse:
    return schemas.AssistantSettingsResponse(
        id=row.id,
        model_name=row.model_name,
        system_prompt_extra=row.system_prompt_extra,
        api_base=row.custom_api_base,
        has_api_key=bool(row.custom_api_key_encrypted),
        tool_domain_overrides=assistant_tools.load_bool_map(row.tool_domain_overrides_json),
        tool_overrides=assistant_tools.load_bool_map(row.tool_overrides_json),
        mcp_store_enabled=row.mcp_store_enabled,
        updated_at=row.updated_at,
    )


@router.get("/settings", response_model=schemas.AssistantSettingsResponse)
def get_settings(db: Session = Depends(get_db)) -> schemas.AssistantSettingsResponse:
    return _settings_to_response(assistant_tools.get_or_create_settings(db))


@router.put("/settings", response_model=schemas.AssistantSettingsResponse)
def update_settings(
    body: schemas.AssistantSettingsUpdate, db: Session = Depends(get_db),
) -> schemas.AssistantSettingsResponse:
    row = assistant_tools.get_or_create_settings(db)
    if body.model_name is not None:
        row.model_name = body.model_name or None
    if body.system_prompt_extra is not None:
        row.system_prompt_extra = body.system_prompt_extra or None
    if body.api_base is not None:
        row.custom_api_base = (body.api_base or "").strip() or None
    if body.api_key is not None:
        key = body.api_key.strip()
        if key:
            try:
                row.custom_api_key_encrypted = registry_credentials_service.encrypt_secret(key)
            except ValueError as e:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
        else:
            row.custom_api_key_encrypted = None

    # Capability fields: omitted = don't touch; present = full replace. Bump
    # catalog_version so assistant_tools.get_catalog()'s version-aware cache
    # picks the change up on its very next call.
    capability_touched = False
    if body.tool_domain_overrides is not None:
        valid_keys = {d.key for d in assistant_tool_domains.TOOL_DOMAINS}
        unknown = sorted(set(body.tool_domain_overrides) - valid_keys)
        if unknown:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown tool domain key(s): {', '.join(unknown)}",
            )
        row.tool_domain_overrides_json = json.dumps(body.tool_domain_overrides) if body.tool_domain_overrides else None
        capability_touched = True
    if body.tool_overrides is not None:
        row.tool_overrides_json = json.dumps(body.tool_overrides) if body.tool_overrides else None
        capability_touched = True
    if body.mcp_store_enabled is not None:
        row.mcp_store_enabled = body.mcp_store_enabled
        capability_touched = True
    if capability_touched:
        row.catalog_version = (row.catalog_version or 0) + 1

    db.commit()
    db.refresh(row)
    return _settings_to_response(row)


# --- tool catalog / skills allowlist --------------------------------------------


@router.get("/tool-catalog", response_model=schemas.AssistantToolCatalogResponse)
async def get_tool_catalog(db: Session = Depends(get_db)) -> schemas.AssistantToolCatalogResponse:
    info = await assistant_tools.describe_capabilities(db)
    return schemas.AssistantToolCatalogResponse(
        domains=[schemas.AssistantToolDomainInfo(**d) for d in info["domains"]],
        always_on_tools=info["always_on_tools"],
        total_tool_count=info["total_tool_count"],
        included_tool_count=info["included_tool_count"],
        max_tools=info["max_tools"],
        truncated=info["truncated"],
        dropped_domain_keys=info["dropped_domain_keys"],
    )


def _latest_skill_entries(db: Session) -> List[models.SkillEntry]:
    """One row per skill name (latest version), mirroring
    app/api/skills.py::_latest_entry."""
    rows = db.query(models.SkillEntry).all()
    by_name: Dict[str, Dict[str, models.SkillEntry]] = {}
    for row in rows:
        by_name.setdefault(row.name, {})[row.version] = row
    return [versions[highest_semver(list(versions))] for versions in by_name.values()]


def _skills_allowlist_response(db: Session) -> List[schemas.AssistantSkillEnablementOut]:
    entries = sorted(_latest_skill_entries(db), key=lambda e: e.name)
    enablements = {row.skill_name: row for row in db.query(models.AssistantSkillEnablement).all()}
    out = []
    for entry in entries:
        overlay = entry.overlay_json or {}
        enablement = enablements.get(entry.name)
        out.append(schemas.AssistantSkillEnablementOut(
            skill_name=entry.name,
            display_name=overlay.get("display_name"),
            description=entry.description,
            enabled=enablement is not None,
            enabled_by=enablement.enabled_by if enablement else None,
            enabled_at=enablement.enabled_at if enablement else None,
        ))
    return out


@router.get("/skills", response_model=list[schemas.AssistantSkillEnablementOut])
def get_skills_allowlist(db: Session = Depends(get_db)) -> List[schemas.AssistantSkillEnablementOut]:
    # Mirrors main.py's SKILLS_ENABLED gate: when the Agent Skills feature
    # itself is off, there's nothing to allowlist -- return an empty list
    # rather than 404ing (this endpoint belongs to the always-registered
    # assistant router, not the skills router).
    if not settings.skills_flag:
        return []
    return _skills_allowlist_response(db)


@router.put("/skills", response_model=list[schemas.AssistantSkillEnablementOut])
def update_skills_allowlist(
    body: schemas.AssistantSkillEnablementUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth_api.get_current_user),
) -> List[schemas.AssistantSkillEnablementOut]:
    known_names = {entry.name for entry in _latest_skill_entries(db)}
    requested = set(body.skill_names)
    unknown = sorted(requested - known_names)
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown skill name(s): {', '.join(unknown)}",
        )

    existing = {row.skill_name: row for row in db.query(models.AssistantSkillEnablement).all()}
    changed = False
    for name in requested - existing.keys():
        db.add(models.AssistantSkillEnablement(skill_name=name, enabled_by=current_user.username))
        changed = True
    for name in existing.keys() - requested:
        db.delete(existing[name])
        changed = True

    if changed:
        settings_row = assistant_tools.get_or_create_settings(db)
        settings_row.catalog_version = (settings_row.catalog_version or 0) + 1

    db.commit()
    return _skills_allowlist_response(db)


# --- conversations --------------------------------------------------------------


@router.get("/conversations", response_model=list[schemas.AssistantConversationResponse])
def list_conversations(
    db: Session = Depends(get_db), current_user: models.User = Depends(auth_api.get_current_user),
):
    return (
        db.query(models.AssistantConversation)
        .filter(models.AssistantConversation.user_id == current_user.id)
        .order_by(models.AssistantConversation.created_at.desc())
        .all()
    )


@router.post(
    "/conversations", response_model=schemas.AssistantConversationResponse, status_code=status.HTTP_201_CREATED,
)
def create_conversation(
    db: Session = Depends(get_db), current_user: models.User = Depends(auth_api.get_current_user),
):
    convo = models.AssistantConversation(user_id=current_user.id)
    db.add(convo)
    db.commit()
    db.refresh(convo)
    return convo


def _get_owned_conversation(db: Session, conversation_id: int, user_id: int) -> models.AssistantConversation:
    convo = (
        db.query(models.AssistantConversation)
        .filter(models.AssistantConversation.id == conversation_id, models.AssistantConversation.user_id == user_id)
        .first()
    )
    if convo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return convo


@router.get("/conversations/{conversation_id}", response_model=schemas.AssistantConversationDetail)
def get_conversation(
    conversation_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(auth_api.get_current_user),
):
    convo = _get_owned_conversation(db, conversation_id, current_user.id)
    messages = (
        db.query(models.AssistantMessage)
        .filter(models.AssistantMessage.conversation_id == convo.id)
        .order_by(models.AssistantMessage.id.asc())
        .all()
    )
    actions = (
        db.query(models.AssistantAction)
        .join(models.AssistantMessage, models.AssistantAction.message_id == models.AssistantMessage.id)
        .filter(models.AssistantMessage.conversation_id == convo.id)
        .order_by(models.AssistantAction.id.asc())
        .all()
    )
    return schemas.AssistantConversationDetail(conversation=convo, messages=messages, actions=actions)  # type: ignore[arg-type]


@router.delete("/conversations/{conversation_id}", response_model=schemas.AssistantConversationDeleteResponse)
def delete_conversation(
    conversation_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(auth_api.get_current_user),
) -> schemas.AssistantConversationDeleteResponse:
    convo = _get_owned_conversation(db, conversation_id, current_user.id)
    message_ids = [
        row[0] for row in
        db.query(models.AssistantMessage.id).filter(models.AssistantMessage.conversation_id == convo.id).all()
    ]
    if message_ids:
        db.query(models.AssistantAction).filter(models.AssistantAction.message_id.in_(message_ids)).delete(
            synchronize_session=False,
        )
    db.query(models.AssistantMessage).filter(models.AssistantMessage.conversation_id == convo.id).delete(
        synchronize_session=False,
    )
    db.delete(convo)
    db.commit()
    return schemas.AssistantConversationDeleteResponse(success=True)


# --- background helpers ---------------------------------------------------------


def _run_turn_background(conversation_id: int, user_id: int, access_token: str) -> None:
    """Own DB session -- mirrors app/api/mcp.py's `_run_image_install_async`
    (a request-scoped session isn't thread/loop-safe to reuse from a
    background thread).
    """
    db = SessionLocal()
    try:
        asyncio.run(assistant_service.run_turn(db, conversation_id, user_id, access_token))
    except Exception:
        logger.exception("assistant background run_turn crashed for conversation %s", conversation_id)
    finally:
        db.close()


def _resolve_action_background(action_id: int, decided_by_user_id: int, access_token: str, approve: bool) -> None:
    db = SessionLocal()
    try:
        asyncio.run(assistant_service.resolve_action(db, action_id, decided_by_user_id, access_token, approve))
    except Exception:
        logger.exception("assistant background resolve_action crashed for action %s", action_id)
    finally:
        db.close()


def _require_bearer_token(request: Request) -> str:
    token = get_token_from_request(request)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")
    return token


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=schemas.AssistantMessageResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def post_message(
    conversation_id: int,
    body: schemas.AssistantMessageCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth_api.get_current_user),
):
    convo = _get_owned_conversation(db, conversation_id, current_user.id)
    token = _require_bearer_token(request)

    # A pending action's tool_call_id has no matching tool-role reply yet --
    # OpenAI/LiteLLM's protocol requires one for every tool_call_id in the
    # preceding assistant message before the next completion call. Starting a
    # new turn now would send that dangling tool_call in history and get every
    # future completion in this conversation permanently rejected with a 400.
    if assistant_service.has_pending_action(db, convo.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An earlier action is still awaiting your approval. Approve or reject it before sending a new message.",
        )

    # A brand-new turn should never start already-stopped -- clear any stale
    # flag left over from a Stop click after the previous turn had already
    # finished (see assistant_service._check_and_clear_stop).
    convo.stop_requested = False

    msg = models.AssistantMessage(conversation_id=convo.id, role="user", content=body.content)
    db.add(msg)
    db.commit()
    db.refresh(msg)

    threading.Thread(
        target=_run_turn_background, args=(convo.id, current_user.id, token), daemon=True,
    ).start()
    return msg


@router.post(
    "/conversations/{conversation_id}/stop",
    response_model=schemas.AssistantConversationResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def stop_conversation(
    conversation_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(auth_api.get_current_user),
):
    """Request that the in-flight turn (if any) stop at its next checkpoint --
    see assistant_service._check_and_clear_stop. Best-effort/cooperative: if
    no turn is currently running, this is a harmless no-op cleared by the next
    turn's start.
    """
    convo = _get_owned_conversation(db, conversation_id, current_user.id)
    convo.stop_requested = True
    db.commit()
    db.refresh(convo)
    return convo


# --- SSE stream ------------------------------------------------------------------


def _message_to_dict(m: models.AssistantMessage) -> dict:
    return {
        "id": m.id,
        "conversation_id": m.conversation_id,
        "role": m.role,
        "content": m.content,
        "tool_calls_json": m.tool_calls_json,
        "tool_call_id": m.tool_call_id,
        "created_at": m.created_at.isoformat() if m.created_at else None,
    }


def _action_to_dict(a: models.AssistantAction) -> dict:
    return {
        "id": a.id,
        "message_id": a.message_id,
        "tool_name": a.tool_name,
        "arguments_json": a.arguments_json,
        "status": a.status,
        "result_json": a.result_json,
        "proposed_at": a.proposed_at.isoformat() if a.proposed_at else None,
        "decided_at": a.decided_at.isoformat() if a.decided_at else None,
        "executed_at": a.executed_at.isoformat() if a.executed_at else None,
    }


_STREAM_POLL_SECONDS = 0.4
_STREAM_MAX_IDLE_SECONDS = 120


@router.get("/conversations/{conversation_id}/stream")
def stream_conversation(
    conversation_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(auth_api.get_current_user),
):
    """Poll this conversation's messages/actions for changes and forward them
    as SSE events. Polling-based, per the same worker-process constraint that
    shapes `assistant_service.run_turn` -- see that module's docstring and
    `app/api/installations.py::stream_installation_status`, which this mirrors.
    """
    convo = _get_owned_conversation(db, conversation_id, current_user.id)

    def event_generator():
        last_message_state: Dict[int, tuple] = {}
        last_action_state: Dict[int, str] = {}
        idle_since = time.monotonic()

        try:
            while True:
                db.expire_all()
                changed = False

                messages = (
                    db.query(models.AssistantMessage)
                    .filter(models.AssistantMessage.conversation_id == convo.id)
                    .order_by(models.AssistantMessage.id.asc())
                    .all()
                )
                for m in messages:
                    state = (m.role, m.content, m.tool_calls_json)
                    if last_message_state.get(m.id) != state:
                        last_message_state[m.id] = state
                        changed = True
                        yield f"data: {json.dumps({'type': 'message', 'message': _message_to_dict(m)})}\n\n"

                actions = (
                    db.query(models.AssistantAction)
                    .join(models.AssistantMessage, models.AssistantAction.message_id == models.AssistantMessage.id)
                    .filter(models.AssistantMessage.conversation_id == convo.id)
                    .order_by(models.AssistantAction.id.asc())
                    .all()
                )
                for a in actions:
                    if last_action_state.get(a.id) != a.status:
                        last_action_state[a.id] = a.status
                        changed = True
                        yield f"data: {json.dumps({'type': 'action', 'action': _action_to_dict(a)})}\n\n"

                now = time.monotonic()
                if changed:
                    idle_since = now
                elif now - idle_since > _STREAM_MAX_IDLE_SECONDS:
                    # Bound the lifetime of this polling loop/thread -- a chat
                    # turn has no single terminal DB state to break on the way
                    # installations.py's stream does, so this is a defensive
                    # cap instead. The frontend's EventSource reconnects.
                    yield f"data: {json.dumps({'type': 'idle'})}\n\n"
                    break

                time.sleep(_STREAM_POLL_SECONDS)
        except GeneratorExit:
            return

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# --- actions -----------------------------------------------------------------


def _get_action_or_404(db: Session, action_id: int) -> models.AssistantAction:
    """Not scoped to the requesting admin's own conversations: any admin may
    approve/reject any pending action -- multiple admins can share the
    workspace, and RBAC/audit key off whoever actually clicks Approve/Reject,
    not who the assistant originally proposed the action to.
    """
    action = db.query(models.AssistantAction).filter(models.AssistantAction.id == action_id).first()
    if action is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Action not found")
    return action


def _require_pending(action: models.AssistantAction) -> None:
    if action.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=f"Action is not pending (status={action.status})",
        )


@router.post(
    "/actions/{action_id}/approve", response_model=schemas.AssistantActionResponse, status_code=status.HTTP_202_ACCEPTED,
)
def approve_action(
    action_id: int, request: Request, db: Session = Depends(get_db), current_user: models.User = Depends(auth_api.get_current_user),
):
    action = _get_action_or_404(db, action_id)
    _require_pending(action)
    token = _require_bearer_token(request)
    threading.Thread(
        target=_resolve_action_background, args=(action.id, current_user.id, token, True), daemon=True,
    ).start()
    return action


@router.post(
    "/actions/{action_id}/reject", response_model=schemas.AssistantActionResponse, status_code=status.HTTP_202_ACCEPTED,
)
def reject_action(
    action_id: int, request: Request, db: Session = Depends(get_db), current_user: models.User = Depends(auth_api.get_current_user),
):
    action = _get_action_or_404(db, action_id)
    _require_pending(action)
    token = _require_bearer_token(request)
    threading.Thread(
        target=_resolve_action_background, args=(action.id, current_user.id, token, False), daemon=True,
    ).start()
    return action


# --- standing background tasks ---------------------------------------------------


def _mint_task_service_token(db: Session, task_name: str, user_id: int) -> "tuple[int, str]":
    """Mint a fresh admin-role `wpat_` token for a new AssistantTask, mirroring
    `app/api/auth.py::create_service_token`. Admin role (not the viewer role
    `openwebui_bridge.ensure_service_token` mints for its bridge tokens) so an
    unattended task run gets the same tool-calling parity as the admin's own
    live session would -- mutating tool calls still stop at a pending
    AssistantAction regardless of which role proposed them.
    """
    admin_role = db.query(models.Role).filter(models.Role.name == "admin").first()
    if admin_role is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="'admin' role is missing; cannot mint a task service token",
        )
    plaintext = auth_service.generate_service_token()
    st = models.ServiceToken(
        name=f"assistant-task-{task_name}",
        token_hash=auth_service.hash_token(plaintext),
        role_id=admin_role.id,
        created_by_user_id=user_id,
    )
    db.add(st)
    db.flush()
    return st.id, plaintext


def _task_to_response(task: models.AssistantTask) -> schemas.AssistantTaskResponse:
    return schemas.AssistantTaskResponse(
        id=task.id,
        name=task.name,
        prompt=task.prompt,
        conversation_id=task.conversation_id,
        created_by_user_id=task.created_by_user_id,
        interval_seconds=task.interval_seconds,
        enabled=task.enabled,
        next_run_at=task.next_run_at,
        claim_status=task.claim_status,
        last_run_at=task.last_run_at,
        last_run_status=task.last_run_status,
        last_error=task.last_error,
        run_count=task.run_count,
        has_service_token=bool(task.service_token_encrypted),
        created_at=task.created_at,
        updated_at=task.updated_at,
    )


def _get_task_or_404(db: Session, task_id: int) -> models.AssistantTask:
    """Not scoped to the creating admin -- any admin can see/manage any task,
    same precedent as _get_action_or_404 above.
    """
    task = db.query(models.AssistantTask).filter(models.AssistantTask.id == task_id).first()
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return task


@router.post("/tasks", response_model=schemas.AssistantTaskResponse, status_code=status.HTTP_201_CREATED)
def create_task(
    body: schemas.AssistantTaskCreate, db: Session = Depends(get_db),
    current_user: models.User = Depends(auth_api.get_current_user),
) -> schemas.AssistantTaskResponse:
    if body.interval_seconds <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="interval_seconds must be positive")

    # A dedicated conversation, owned by the creating admin, so this task's
    # results show up in the existing chat UI/SSE stream like any other thread.
    convo = models.AssistantConversation(user_id=current_user.id)
    db.add(convo)
    db.flush()

    service_token_id, plaintext = _mint_task_service_token(db, body.name, current_user.id)
    try:
        encrypted = registry_credentials_service.encrypt_secret(plaintext)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    task = models.AssistantTask(
        name=body.name,
        prompt=body.prompt,
        conversation_id=convo.id,
        created_by_user_id=current_user.id,
        interval_seconds=body.interval_seconds,
        enabled=True,
        # Fires promptly as a "wired up" confirmation rather than waiting a
        # full interval before the admin sees anything happen.
        next_run_at=datetime.now(timezone.utc),
        service_token_id=service_token_id,
        service_token_encrypted=encrypted,
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return _task_to_response(task)


@router.get("/tasks", response_model=schemas.AssistantTaskListResponse)
def list_tasks(db: Session = Depends(get_db)) -> schemas.AssistantTaskListResponse:
    tasks = db.query(models.AssistantTask).order_by(models.AssistantTask.id.desc()).all()
    return schemas.AssistantTaskListResponse(tasks=[_task_to_response(t) for t in tasks])


@router.get("/tasks/{task_id}", response_model=schemas.AssistantTaskResponse)
def get_task(task_id: int, db: Session = Depends(get_db)) -> schemas.AssistantTaskResponse:
    return _task_to_response(_get_task_or_404(db, task_id))


@router.put("/tasks/{task_id}", response_model=schemas.AssistantTaskResponse)
def update_task(
    task_id: int, body: schemas.AssistantTaskUpdate, db: Session = Depends(get_db),
) -> schemas.AssistantTaskResponse:
    task = _get_task_or_404(db, task_id)
    if body.name is not None:
        task.name = body.name
    if body.prompt is not None:
        task.prompt = body.prompt
    if body.interval_seconds is not None:
        if body.interval_seconds <= 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="interval_seconds must be positive")
        task.interval_seconds = body.interval_seconds
    if body.enabled is not None:
        # This is how pause/resume works -- no separate endpoint.
        task.enabled = body.enabled
    db.commit()
    db.refresh(task)
    return _task_to_response(task)


@router.delete("/tasks/{task_id}", response_model=schemas.AssistantTaskDeleteResponse)
def delete_task(task_id: int, db: Session = Depends(get_db)) -> schemas.AssistantTaskDeleteResponse:
    """Revokes the associated ServiceToken and removes the row, leaving the
    dedicated conversation/history intact -- mirrors how a RestoreJob row
    outlives a deleted BackupSchedule.
    """
    task = _get_task_or_404(db, task_id)
    if task.service_token_id is not None:
        st = db.query(models.ServiceToken).filter(models.ServiceToken.id == task.service_token_id).first()
        if st is not None and st.revoked_at is None:
            st.revoked_at = datetime.now(timezone.utc)
    db.delete(task)
    db.commit()
    return schemas.AssistantTaskDeleteResponse(success=True)
