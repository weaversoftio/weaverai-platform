"""Platform Assistant orchestration: system prompt, the agentic tool-calling
loop, and the human-approval pause/resume flow for mutating tool calls.

Everything here persists to the DB (`AssistantMessage`/`AssistantAction` rows)
as it's produced rather than holding state in-process: the production
deployment runs multiple uvicorn workers (`backend/Dockerfile`), so the
background task that runs a turn and the SSE endpoint polling it may be in
different worker processes -- there is no in-process queue/pub-sub that could
bridge them. See `app/api/assistant.py`'s stream endpoint, which polls this
same DB state, mirroring `app/api/installations.py::stream_installation_status`.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Callable, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app import catalog_paths, models
from app.services import assistant_tools, litellm_client

logger = logging.getLogger(__name__)

MAX_ROUND_TRIPS = 8
_FLUSH_INTERVAL_SECONDS = 0.4

_GATEWAY_UNAVAILABLE_TEXT = (
    "I can't reach a model backend right now (the platform's LiteLLM gateway may not be "
    "installed or may be missing its master key, or a custom API endpoint configured in "
    "Assistant Settings may be unreachable/misconfigured). Please check the LiteLLM "
    "component's status or your Assistant Settings, and try again."
)

_PERSONA_PROMPT = """You are the WeaverAI Platform Assistant, an admin-only in-app helper for \
the WeaverAI Platform -- a Kubernetes infrastructure management UI. You help admins \
understand and operate their platform: connected clusters, installed components, \
inference deployments, backups, Agent Skills, and more, via the same tools the \
platform's own MCP server exposes to external agents.

Ground rules:
- Prefer read-only tools first: look things up before proposing a change.
- Never invent resource names, IDs, namespaces, or hostnames -- find them with a tool, \
or ask the admin to confirm if a lookup doesn't turn one up.
- If a request is ambiguous (which cluster, which component, which deployment...), ask \
a brief clarifying question rather than guessing.
- Before proposing a mutating action (install/uninstall/delete/restart/write/etc.), \
briefly explain your reasoning and what will change. Mutating actions always pause for \
the admin's explicit approval before they run -- you cannot bypass this, so don't claim \
an action has happened until you see its tool result confirming it did.
- Use the `docs_search` tool to check the platform's own documentation before answering \
questions about how a feature works, instead of guessing from general knowledge.
- Your own toolset is admin-configurable (which tool domains and Agent Skills you may use). \
If asked what you can currently do, or to gain/lose a capability (e.g. "give yourself access \
to cluster tools", "let yourself read the deploy-checklist skill"), use \
`assistant_list_capabilities` to see current state and valid keys, then propose the change via \
`assistant_update_own_settings` -- it pauses for admin approval like any other mutating action.
"""

_NAV_MAP_UNAVAILABLE_NOTE = (
    "\n\n(The platform's documentation index (docs/README.md) could not be read in this "
    "environment -- rely on tool calls, docs_search, and the admin's own description of what "
    "they need.)"
)


def _read_docs_index() -> Optional[str]:
    """Best-effort read of docs/README.md (the documentation map).

    Uses `catalog_paths.get_docs_root()`, which tolerates deployments where
    `docs/` is not mounted (returns None -> the prompt gets a neutral note).
    """
    docs_root = catalog_paths.get_docs_root()
    if docs_root is None:
        return None
    candidate = docs_root / "README.md"
    if not candidate.is_file():
        return None
    try:
        return candidate.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None


def _extract_nav_sections(text: str) -> Optional[str]:
    """Pull just the "Start here" table (and a "Known gaps" section, if any) out of
    the docs index, verbatim, rather than folding the whole file into the prompt.
    """
    parts = re.split(r"(?m)^(## .+)$", text)
    wanted: List[str] = []
    # re.split with a capturing group interleaves: [preamble, header1, body1, header2, body2, ...]
    for i in range(1, len(parts), 2):
        header = parts[i].strip()
        body = parts[i + 1].strip() if i + 1 < len(parts) else ""
        if header.lower().startswith("## start here") or header.lower().startswith("## known gaps"):
            wanted.append(f"{header}\n\n{body}")
    return "\n\n".join(wanted) if wanted else None


def _build_system_prompt(db: Session) -> str:
    prompt = _PERSONA_PROMPT

    docs_index = _read_docs_index()
    nav_sections = _extract_nav_sections(docs_index) if docs_index else None
    if nav_sections:
        prompt += "\n\n## Platform navigation map (from docs/README.md)\n\n" + nav_sections
    else:
        prompt += _NAV_MAP_UNAVAILABLE_NOTE

    settings_row = db.query(models.AssistantSettings).first()
    if settings_row and settings_row.system_prompt_extra:
        prompt += "\n\n## Admin-configured additional instructions\n\n" + settings_row.system_prompt_extra

    return prompt


# --- message persistence / reconstruction -----------------------------------


def _append_message(
    db: Session, conversation_id: int, role: str, content: Optional[str],
    tool_call_id: Optional[str] = None, tool_calls: Optional[List[dict]] = None,
) -> models.AssistantMessage:
    msg = models.AssistantMessage(
        conversation_id=conversation_id,
        role=role,
        content=content,
        tool_call_id=tool_call_id,
        tool_calls_json=json.dumps(tool_calls) if tool_calls else None,
    )
    db.add(msg)
    db.commit()
    db.refresh(msg)
    return msg


def _append_tool_result(db: Session, conversation_id: int, tool_call_id: Optional[str], result: Any) -> models.AssistantMessage:
    try:
        content = json.dumps(result, default=str)
    except (TypeError, ValueError):
        content = json.dumps({"result": str(result)})
    return _append_message(db, conversation_id, role="tool", content=content, tool_call_id=tool_call_id)


def _build_message_history(db: Session, conversation_id: int) -> List[dict]:
    rows = (
        db.query(models.AssistantMessage)
        .filter(models.AssistantMessage.conversation_id == conversation_id)
        .order_by(models.AssistantMessage.id.asc())
        .all()
    )
    out: List[dict] = []
    for m in rows:
        if m.role == "assistant" and not m.content and not m.tool_calls_json:
            # A placeholder row from a turn that never got to finalize (e.g. the
            # process crashed mid-stream) -- skip rather than send an empty
            # assistant turn back to the model.
            continue
        entry: Dict[str, Any] = {"role": m.role}
        if m.role == "tool":
            entry["tool_call_id"] = m.tool_call_id
            entry["content"] = m.content or ""
        else:
            if m.content is not None:
                entry["content"] = m.content
            if m.role == "assistant" and m.tool_calls_json:
                try:
                    entry["tool_calls"] = json.loads(m.tool_calls_json)
                except ValueError:
                    pass
        out.append(entry)
    return out


def has_pending_action(db: Session, conversation_id: int) -> bool:
    """Whether a conversation has a mutating tool call still awaiting a human
    decision. Shared by `app/api/assistant.py::post_message` (refuses to
    start a new turn while one is outstanding -- a pending action's
    tool_call_id has no matching tool-role reply yet, and OpenAI/LiteLLM's
    protocol requires one for every tool_call_id in the preceding assistant
    message before the next completion call) and
    `app/services/assistant_task_poller.py::_fire_task` (skips a tick rather
    than posting a new prompt on top of an unresolved approval).
    """
    return (
        db.query(models.AssistantAction)
        .join(models.AssistantMessage, models.AssistantAction.message_id == models.AssistantMessage.id)
        .filter(
            models.AssistantMessage.conversation_id == conversation_id,
            models.AssistantAction.status == "pending",
        )
        .first()
        is not None
    )


def _message_round_trips_since_last_user(db: Session, conversation_id: int) -> int:
    """How many assistant round-trips already happened in the *current* turn
    (since the most recent user message). There's no dedicated counter column
    on any model, so this is derived from message history -- which is the
    single source of truth this feature persists everything to anyway. Needed
    so the 8-round-trip cap stays correct across a pending-action pause/resume.
    """
    last_user = (
        db.query(models.AssistantMessage)
        .filter(models.AssistantMessage.conversation_id == conversation_id, models.AssistantMessage.role == "user")
        .order_by(models.AssistantMessage.id.desc())
        .first()
    )
    q = db.query(models.AssistantMessage).filter(
        models.AssistantMessage.conversation_id == conversation_id,
        models.AssistantMessage.role == "assistant",
    )
    if last_user:
        q = q.filter(models.AssistantMessage.id > last_user.id)
    return q.count()


# --- model resolution ---------------------------------------------------------


async def _resolve_model(db: Session) -> Optional[str]:
    settings_row = db.query(models.AssistantSettings).first()
    if settings_row and settings_row.model_name:
        return settings_row.model_name

    models_list = await litellm_client.list_models(db)
    if not models_list:
        return None
    # No model pinned in AssistantSettings: fall back to the sole registered
    # model when there's exactly one, else deterministically the first one
    # (admins with several models registered should pin one explicitly).
    entry = models_list[0]
    return entry.get("model_name") or None


# --- streaming consumption ----------------------------------------------------


async def _consume_stream(
    db: Session, stream: AsyncGenerator[bytes, None], assistant_msg: models.AssistantMessage,
    should_stop: Callable[[], bool],
) -> Tuple[Optional[str], Optional[List[dict]], bool]:
    """Consume an OpenAI-compatible SSE stream, periodically flushing
    accumulated text into `assistant_msg.content` (so DB pollers see
    progress), and return the final (content, tool_calls, stopped) once it
    ends. `should_stop` is polled at the same cadence as the flush -- if it
    ever returns True, the stream is closed early and tool_calls is dropped
    (any partially-buffered call args are incomplete and shouldn't be acted on).
    """
    content_parts: List[str] = []
    tool_call_slots: Dict[int, Dict[str, Any]] = {}
    last_flush = time.monotonic()

    async for raw_line in stream:
        try:
            line = raw_line.decode("utf-8", errors="ignore").strip()
        except Exception:
            continue
        if not line.startswith("data:"):
            continue
        payload = line[len("data:"):].strip()
        if payload == "[DONE]":
            break
        try:
            event = json.loads(payload)
        except ValueError:
            continue

        choices = event.get("choices") or []
        if not choices:
            continue
        delta = choices[0].get("delta") or {}

        if delta.get("content"):
            content_parts.append(delta["content"])

        for tc in delta.get("tool_calls") or []:
            idx = tc.get("index", 0)
            slot = tool_call_slots.setdefault(
                idx, {"id": None, "type": "function", "function": {"name": "", "arguments": ""}}
            )
            if tc.get("id"):
                slot["id"] = tc["id"]
            fn = tc.get("function") or {}
            if fn.get("name"):
                slot["function"]["name"] += fn["name"]
            if fn.get("arguments"):
                slot["function"]["arguments"] += fn["arguments"]

        now = time.monotonic()
        if content_parts and now - last_flush >= _FLUSH_INTERVAL_SECONDS:
            assistant_msg.content = "".join(content_parts)
            db.commit()
            last_flush = now
            if should_stop():
                await stream.aclose()
                return "".join(content_parts) or None, None, True

    final_content = "".join(content_parts) or None
    final_tool_calls = [tool_call_slots[i] for i in sorted(tool_call_slots)] if tool_call_slots else None
    return final_content, final_tool_calls, False


# --- tool execution ------------------------------------------------------------


async def _execute_tool(tool: assistant_tools.AssistantTool, args: dict, access_token: str) -> Any:
    """Run a tool's callable in-process, as the requesting admin, via waip_mcp's
    per-call bearer override -- see mcp/src/waip_mcp/client.py::bearer_override.
    Never raises: any failure becomes an `{"error": ...}` payload so the model
    (and, ultimately, the admin) sees it rather than the turn silently dying.
    """
    from waip_mcp.client import bearer_override

    try:
        with bearer_override(access_token):
            return await tool.callable(**args)
    except Exception as e:
        logger.warning("assistant tool call %r failed: %s", tool.name, e)
        return {"error": str(e)}


# --- the agentic loop ----------------------------------------------------------


async def run_turn(db: Session, conversation_id: int, user_id: int, access_token: str) -> None:
    """Entry point for a freshly-posted user message. Always starts at
    round_trips_done=0 -- a brand new user message means zero assistant
    round-trips have happened since it, by definition.
    """
    convo = db.query(models.AssistantConversation).filter(models.AssistantConversation.id == conversation_id).first()
    if convo is None:
        logger.warning("assistant run_turn: conversation %s not found", conversation_id)
        return
    try:
        await _continue_turn(db, convo, access_token, round_trips_done=0)
    except Exception:
        logger.exception("assistant run_turn crashed for conversation %s", conversation_id)
        _safe_crash_message(db, conversation_id)


async def resolve_action(db: Session, action_id: int, decided_by_user_id: int, access_token: str, approve: bool) -> None:
    """Approve or reject a pending AssistantAction, then resume the paused
    turn once every sibling tool-call proposed alongside it also has a
    response (OpenAI/LiteLLM's protocol requires a tool-role reply for every
    tool_call_id in the preceding assistant message before the next
    completion call -- see the sibling-check below).
    """
    action = db.query(models.AssistantAction).filter(models.AssistantAction.id == action_id).first()
    if action is None:
        logger.warning("assistant resolve_action: action %s not found", action_id)
        return
    if action.status != "pending":
        logger.info("assistant resolve_action: action %s already resolved (status=%s)", action_id, action.status)
        return

    assistant_msg = db.query(models.AssistantMessage).filter(models.AssistantMessage.id == action.message_id).first()
    if assistant_msg is None:
        logger.error("assistant resolve_action: parent message %s missing for action %s", action.message_id, action_id)
        return
    convo = db.query(models.AssistantConversation).filter(models.AssistantConversation.id == assistant_msg.conversation_id).first()
    if convo is None:
        logger.error("assistant resolve_action: conversation missing for action %s", action_id)
        return

    try:
        action.decided_by_user_id = decided_by_user_id
        action.decided_at = datetime.now(timezone.utc)

        tool_call_id = await _tool_call_id_for_action(db, assistant_msg, action)

        if not approve:
            action.status = "rejected"
            db.commit()
            _append_tool_result(db, convo.id, tool_call_id, {"error": "User declined this action."})
        else:
            action.status = "approved"
            db.commit()

            catalog = await assistant_tools.get_catalog(db)
            tool = catalog.get(action.tool_name)
            try:
                args = json.loads(action.arguments_json or "{}")
            except ValueError:
                args = {}

            if tool is None:
                result: Any = {"error": f"Unknown tool '{action.tool_name}'"}
                action.status = "failed"
            else:
                result = await _execute_tool(tool, args, access_token)
                action.status = "failed" if isinstance(result, dict) and "error" in result else "executed"

            action.result_json = json.dumps(result, default=str)
            action.executed_at = datetime.now(timezone.utc)
            db.commit()
            _append_tool_result(db, convo.id, tool_call_id, result)

        remaining_pending = (
            db.query(models.AssistantAction)
            .filter(models.AssistantAction.message_id == assistant_msg.id, models.AssistantAction.status == "pending")
            .count()
        )
        if remaining_pending > 0:
            # Other tool_calls from the same assistant turn are still awaiting
            # a human decision -- can't call the model again until they're all
            # answered.
            return

        round_trips_done = _message_round_trips_since_last_user(db, convo.id)
        await _continue_turn(db, convo, access_token, round_trips_done=round_trips_done)
    except Exception:
        logger.exception("assistant resolve_action crashed for action %s", action_id)
        _safe_crash_message(db, assistant_msg.conversation_id if assistant_msg else None)


async def _tool_call_id_for_action(
    db: Session, assistant_msg: models.AssistantMessage, action: models.AssistantAction,
) -> Optional[str]:
    """Recover the `tool_call_id` an AssistantAction corresponds to.

    `AssistantAction` doesn't store it directly, but it doesn't need to: within
    one assistant message's `tool_calls`, `_continue_turn` creates exactly one
    AssistantAction row per mutating call, in the same order those calls
    appear in `tool_calls_json` -- so zipping "mutating calls, in order" against
    "sibling AssistantAction rows, ordered by id" recovers the mapping exactly.
    """
    try:
        tool_calls: List[dict] = json.loads(assistant_msg.tool_calls_json or "[]")
    except ValueError:
        return None

    catalog = await assistant_tools.get_catalog(db)

    def _is_mutating_call(tc: dict) -> bool:
        name = (tc.get("function") or {}).get("name") or ""
        tool = catalog.get(name)
        return tool is None or tool.risk == assistant_tools.MUTATING

    mutating_calls = [tc for tc in tool_calls if _is_mutating_call(tc)]
    siblings = (
        db.query(models.AssistantAction)
        .filter(models.AssistantAction.message_id == assistant_msg.id)
        .order_by(models.AssistantAction.id.asc())
        .all()
    )
    for tc, sibling in zip(mutating_calls, siblings):
        if sibling.id == action.id:
            return tc.get("id")

    logger.error(
        "assistant resolve_action: could not recover tool_call_id for action %s on message %s",
        action.id, assistant_msg.id,
    )
    return None


def _safe_crash_message(db: Session, conversation_id: Optional[int]) -> None:
    if conversation_id is None:
        return
    try:
        db.rollback()
        _append_message(
            db, conversation_id, "assistant",
            "Something went wrong while generating a response. Please try again.",
        )
    except Exception:
        logger.exception("assistant: failed to record the crash message for conversation %s", conversation_id)


def _check_and_clear_stop(db: Session, convo: models.AssistantConversation) -> bool:
    """Poll the cooperative-cancellation flag set by POST .../stop. Refreshes
    `convo` from the DB first -- it may have been flipped by a different
    request's session/transaction. Clears it immediately once observed, so a
    stale flag never leaks into (and prematurely aborts) a later turn.
    """
    db.refresh(convo)
    if not convo.stop_requested:
        return False
    convo.stop_requested = False
    db.commit()
    return True


async def _continue_turn(db: Session, convo: models.AssistantConversation, access_token: str, round_trips_done: int) -> None:
    tool_catalog = await assistant_tools.get_catalog(db)
    tool_specs = [tool.to_openai_spec() for tool in tool_catalog.values()]

    model = await _resolve_model(db)
    if model is None:
        _append_message(db, convo.id, "assistant", _GATEWAY_UNAVAILABLE_TEXT)
        return

    round_trips = round_trips_done
    while True:
        if round_trips >= MAX_ROUND_TRIPS:
            logger.info("assistant: conversation %s hit MAX_ROUND_TRIPS (%d)", convo.id, MAX_ROUND_TRIPS)
            _append_message(
                db, convo.id, "assistant",
                f"I've reached the maximum of {MAX_ROUND_TRIPS} tool-calling steps for this turn. "
                "Let me know if you'd like me to continue from here.",
            )
            return

        if _check_and_clear_stop(db, convo):
            logger.info("assistant: conversation %s turn stopped by user", convo.id)
            return

        history = _build_message_history(db, convo.id)
        system_prompt = _build_system_prompt(db)
        full_messages = [{"role": "system", "content": system_prompt}] + history

        assistant_msg = _append_message(db, convo.id, role="assistant", content=None)

        stream = await litellm_client.chat_completion(
            db, model=model, messages=full_messages, tools=tool_specs or None, stream=True,
        )
        if stream is None:
            assistant_msg.content = _GATEWAY_UNAVAILABLE_TEXT
            db.commit()
            return

        content, tool_calls, stopped = await _consume_stream(
            db, stream, assistant_msg, lambda: _check_and_clear_stop(db, convo),
        )
        assistant_msg.content = content
        if tool_calls:
            assistant_msg.tool_calls_json = json.dumps(tool_calls)
        db.commit()

        if stopped:
            logger.info("assistant: conversation %s turn stopped by user mid-stream", convo.id)
            return

        round_trips += 1

        if not tool_calls:
            return

        created_pending = False
        # Pass 1 (classify, sync/no I/O): parse errors and unknown tools resolve
        # immediately; mutating calls get their pending AssistantAction row created
        # right away (so an approval shows up over SSE without waiting on unrelated
        # read-only calls in the same batch); read-only calls are queued to run
        # concurrently below.
        results_by_index: Dict[int, Tuple[Optional[str], Any]] = {}
        to_run: List[Tuple[int, str, assistant_tools.AssistantTool, dict]] = []
        for idx, call in enumerate(tool_calls):
            fn = call.get("function") or {}
            name = fn.get("name") or ""
            call_id = call.get("id") or ""
            raw_args = fn.get("arguments") or ""

            try:
                args = json.loads(raw_args) if raw_args.strip() else {}
            except ValueError:
                results_by_index[idx] = (
                    call_id, {"error": f"Could not parse tool arguments as JSON: {raw_args!r}"},
                )
                continue

            tool = tool_catalog.get(name)
            if tool is None:
                results_by_index[idx] = (call_id, {"error": f"Unknown tool '{name}'"})
                continue

            if tool.risk == assistant_tools.READ_ONLY:
                to_run.append((idx, call_id, tool, args))
            else:
                db.add(models.AssistantAction(
                    message_id=assistant_msg.id,
                    tool_name=name,
                    arguments_json=json.dumps(args),
                    status="pending",
                ))
                db.commit()
                created_pending = True

        # Pass 2 (concurrent I/O): run every read-only call in parallel.
        # asyncio.gather preserves output order to match input order regardless
        # of completion order, so zipping `to_run` with `results` recovers each
        # (index, call_id, result) triple cleanly. A bounded asyncio.Semaphore
        # could be added here in the future if unbounded fan-out from one
        # round-trip ever becomes a concern -- not needed today since
        # MAX_ROUND_TRIPS already bounds turn size.
        if to_run:
            results = await asyncio.gather(*[_execute_tool(tool, args, access_token) for _, _, tool, args in to_run])
            for (idx, call_id, _tool, _args), result in zip(to_run, results):
                results_by_index[idx] = (call_id, result)

        # Pass 3 (write, sync): append every non-mutating result in original
        # array order -- this matters for how tool-role AssistantMessage rows
        # render in the transcript/SSE stream.
        for idx in sorted(results_by_index):
            call_id, result = results_by_index[idx]
            _append_tool_result(db, convo.id, call_id, result)

        if created_pending:
            # Wait for resolve_action() (per pending sibling) to resume this loop.
            return
        # Every call in this batch was read-only and already has a tool-role
        # response appended above -- loop again with the model.
