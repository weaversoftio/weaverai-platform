"""Orchestration-loop tests for the Platform Assistant: read-only auto-execute,
the mutating-action pause, and the approve/reject -> resume flows.

`litellm_client.chat_completion` is stubbed with a small scripted-turn fake so
these don't need a real LiteLLM gateway; `assistant_service._execute_tool` is
stubbed too so these don't actually invoke real waip_mcp tool callables
(which would try real HTTP calls against a backend that isn't running here) --
the tool-calling *loop*, DB persistence, and pause/resume semantics are what's
under test, not the tools themselves (covered separately in
test_assistant_tools.py).
"""
import json

import pytest

from app import models
from app.services import assistant_service, assistant_tools


def _json_sse(delta: dict) -> bytes:
    return (f"data: {json.dumps({'choices': [{'delta': delta}]})}\n").encode()


class _ScriptedGateway:
    """Each call to `chat_completion` pops the next scripted list-of-deltas
    and streams it back as SSE, mimicking one model turn."""

    def __init__(self, turns):
        self._turns = list(turns)
        self.call_count = 0

    async def __call__(self, db, *, model, messages, tools=None, stream=True):
        self.call_count += 1
        if not self._turns:
            raise AssertionError("chat_completion called more times than scripted")
        events = self._turns.pop(0)

        async def _gen():
            for delta in events:
                yield _json_sse(delta)
            yield b"data: [DONE]\n"

        return _gen()


def _tool_call_delta(call_id: str, name: str, arguments: str) -> dict:
    return {
        "tool_calls": [
            {"index": 0, "id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}},
        ],
    }


@pytest.fixture
def admin_user(db) -> models.User:
    role = db.query(models.Role).filter(models.Role.name == "admin").first()
    assert role is not None, "admin role should be seeded by init_db()"
    user = db.query(models.User).filter(models.User.role_id == role.id).first()
    assert user is not None, "an admin user should be seeded by init_db()"
    return user


@pytest.fixture
def conversation(db, admin_user) -> models.AssistantConversation:
    convo = models.AssistantConversation(user_id=admin_user.id)
    db.add(convo)
    db.commit()
    db.refresh(convo)
    # Pin a model so run_turn doesn't need a real LiteLLM /model/info call.
    db.add(models.AssistantSettings(model_name="test-model"))
    db.commit()
    return convo


@pytest.fixture
def fake_execute_tool(monkeypatch):
    calls = []

    async def _fake(tool, args, access_token):
        calls.append((tool.name, args, access_token))
        return {"ok": True, "tool": tool.name}

    monkeypatch.setattr(assistant_service, "_execute_tool", _fake)
    return calls


def _post_user_message(db, conversation, content: str = "hi") -> models.AssistantMessage:
    msg = models.AssistantMessage(conversation_id=conversation.id, role="user", content=content)
    db.add(msg)
    db.commit()
    db.refresh(msg)
    return msg


def _messages(db, conversation):
    return (
        db.query(models.AssistantMessage)
        .filter(models.AssistantMessage.conversation_id == conversation.id)
        .order_by(models.AssistantMessage.id.asc())
        .all()
    )


def _actions(db, conversation):
    return (
        db.query(models.AssistantAction)
        .join(models.AssistantMessage, models.AssistantAction.message_id == models.AssistantMessage.id)
        .filter(models.AssistantMessage.conversation_id == conversation.id)
        .order_by(models.AssistantAction.id.asc())
        .all()
    )


@pytest.mark.asyncio
async def test_read_only_tool_call_auto_executes_and_continues(db, conversation, admin_user, monkeypatch, fake_execute_tool):
    gateway = _ScriptedGateway([
        [_tool_call_delta("call_1", "clusters_list", "{}")],
        [{"content": "Here are your clusters."}],
    ])
    monkeypatch.setattr(assistant_service.litellm_client, "chat_completion", gateway)

    catalog = await assistant_tools.get_catalog(db)
    assert catalog["clusters_list"].risk == assistant_tools.READ_ONLY

    _post_user_message(db, conversation)
    await assistant_service.run_turn(db, conversation.id, admin_user.id, "tok-abc")

    assert gateway.call_count == 2
    assert fake_execute_tool == [("clusters_list", {}, "tok-abc")]
    assert _actions(db, conversation) == []

    msgs = _messages(db, conversation)
    roles = [m.role for m in msgs]
    assert roles == ["user", "assistant", "tool", "assistant"]
    assert msgs[-1].content == "Here are your clusters."
    tool_msg = msgs[2]
    assert json.loads(tool_msg.content)["tool"] == "clusters_list"


@pytest.mark.asyncio
async def test_mutating_tool_call_creates_pending_action_and_pauses(db, conversation, admin_user, monkeypatch, fake_execute_tool):
    gateway = _ScriptedGateway([
        [_tool_call_delta("call_1", "clusters_delete", '{"cluster_id": 1}')],
    ])
    monkeypatch.setattr(assistant_service.litellm_client, "chat_completion", gateway)

    catalog = await assistant_tools.get_catalog(db)
    assert catalog["clusters_delete"].risk == assistant_tools.MUTATING

    _post_user_message(db, conversation)
    await assistant_service.run_turn(db, conversation.id, admin_user.id, "tok-abc")

    # The turn stopped after proposing the mutating call -- no second chat_completion call.
    assert gateway.call_count == 1
    assert fake_execute_tool == []  # not auto-executed

    actions = _actions(db, conversation)
    assert len(actions) == 1
    action = actions[0]
    assert action.status == "pending"
    assert action.tool_name == "clusters_delete"
    assert json.loads(action.arguments_json) == {"cluster_id": 1}


@pytest.mark.asyncio
async def test_approve_executes_and_resumes_the_turn(db, conversation, admin_user, monkeypatch, fake_execute_tool):
    gateway = _ScriptedGateway([
        [_tool_call_delta("call_1", "clusters_delete", '{"cluster_id": 1}')],
        [{"content": "Deleted the cluster."}],
    ])
    monkeypatch.setattr(assistant_service.litellm_client, "chat_completion", gateway)

    _post_user_message(db, conversation)
    await assistant_service.run_turn(db, conversation.id, admin_user.id, "tok-proposer")

    action = _actions(db, conversation)[0]
    assert action.status == "pending"

    await assistant_service.resolve_action(db, action.id, admin_user.id, "tok-approver", approve=True)

    db.refresh(action)
    assert action.status == "executed"
    assert json.loads(action.result_json) == {"ok": True, "tool": "clusters_delete"}
    assert action.decided_by_user_id == admin_user.id
    # Executed with the *approving* admin's token, not the one that started the turn.
    assert fake_execute_tool == [("clusters_delete", {"cluster_id": 1}, "tok-approver")]

    assert gateway.call_count == 2  # resumed and asked the model again
    msgs = _messages(db, conversation)
    assert msgs[-1].role == "assistant"
    assert msgs[-1].content == "Deleted the cluster."

    tool_reply = [m for m in msgs if m.role == "tool"][0]
    assert tool_reply.tool_call_id == "call_1"
    assert json.loads(tool_reply.content) == {"ok": True, "tool": "clusters_delete"}


@pytest.mark.asyncio
async def test_reject_declines_and_resumes_the_turn(db, conversation, admin_user, monkeypatch, fake_execute_tool):
    gateway = _ScriptedGateway([
        [_tool_call_delta("call_1", "clusters_delete", '{"cluster_id": 1}')],
        [{"content": "Understood, I will not delete it."}],
    ])
    monkeypatch.setattr(assistant_service.litellm_client, "chat_completion", gateway)

    _post_user_message(db, conversation)
    await assistant_service.run_turn(db, conversation.id, admin_user.id, "tok-proposer")
    action = _actions(db, conversation)[0]

    await assistant_service.resolve_action(db, action.id, admin_user.id, "tok-rejector", approve=False)

    db.refresh(action)
    assert action.status == "rejected"
    assert fake_execute_tool == []  # never invoked on reject

    msgs = _messages(db, conversation)
    tool_reply = [m for m in msgs if m.role == "tool"][0]
    assert json.loads(tool_reply.content) == {"error": "User declined this action."}
    assert msgs[-1].content == "Understood, I will not delete it."


@pytest.mark.asyncio
async def test_resolve_action_is_a_noop_when_already_resolved(db, conversation, admin_user, monkeypatch, fake_execute_tool):
    gateway = _ScriptedGateway([[_tool_call_delta("call_1", "clusters_delete", "{}")]])
    monkeypatch.setattr(assistant_service.litellm_client, "chat_completion", gateway)

    _post_user_message(db, conversation)
    await assistant_service.run_turn(db, conversation.id, admin_user.id, "tok")
    action = _actions(db, conversation)[0]

    gateway._turns.append([{"content": "done"}])
    await assistant_service.resolve_action(db, action.id, admin_user.id, "tok", approve=True)
    calls_after_first_resolve = list(fake_execute_tool)

    # Resolving an already-resolved action must not re-execute or re-append anything.
    await assistant_service.resolve_action(db, action.id, admin_user.id, "tok", approve=True)
    assert fake_execute_tool == calls_after_first_resolve


@pytest.mark.asyncio
async def test_gateway_unavailable_ends_turn_with_a_visible_message(db, conversation, admin_user, monkeypatch):
    async def _unavailable(db_, *, model, messages, tools=None, stream=True):
        return None

    monkeypatch.setattr(assistant_service.litellm_client, "chat_completion", _unavailable)

    _post_user_message(db, conversation)
    await assistant_service.run_turn(db, conversation.id, admin_user.id, "tok")

    msgs = _messages(db, conversation)
    assert msgs[-1].role == "assistant"
    assert "gateway" in msgs[-1].content.lower()


@pytest.mark.asyncio
async def test_round_trip_cap_stops_gracefully(db, conversation, admin_user, monkeypatch, fake_execute_tool):
    monkeypatch.setattr(assistant_service, "MAX_ROUND_TRIPS", 2)
    # Every turn proposes the same read-only call again -- would loop forever
    # without the cap.
    gateway = _ScriptedGateway([
        [_tool_call_delta("call_1", "clusters_list", "{}")],
        [_tool_call_delta("call_1", "clusters_list", "{}")],
        [_tool_call_delta("call_1", "clusters_list", "{}")],
    ])
    monkeypatch.setattr(assistant_service.litellm_client, "chat_completion", gateway)

    _post_user_message(db, conversation)
    await assistant_service.run_turn(db, conversation.id, admin_user.id, "tok")

    # Cap check happens before starting round 3 (0-indexed: rounds 0 and 1 ran).
    assert gateway.call_count == 2
    msgs = _messages(db, conversation)
    assert "maximum" in msgs[-1].content.lower()


@pytest.mark.asyncio
async def test_stop_requested_before_round_trip_ends_turn_immediately(db, conversation, admin_user, monkeypatch, fake_execute_tool):
    gateway = _ScriptedGateway([[{"content": "should never be reached"}]])
    monkeypatch.setattr(assistant_service.litellm_client, "chat_completion", gateway)

    conversation.stop_requested = True
    db.commit()

    _post_user_message(db, conversation)
    await assistant_service.run_turn(db, conversation.id, admin_user.id, "tok")

    assert gateway.call_count == 0  # never even called the model
    db.refresh(conversation)
    assert conversation.stop_requested is False
    assert [m.role for m in _messages(db, conversation)] == ["user"]


@pytest.mark.asyncio
async def test_stop_requested_mid_stream_ends_turn_and_drops_partial_tool_call(db, conversation, admin_user, monkeypatch, fake_execute_tool):
    # Flush (and therefore the stop check, which runs at the same cadence) on
    # every delta instead of waiting a real 0.4s, so this test runs instantly.
    monkeypatch.setattr(assistant_service, "_FLUSH_INTERVAL_SECONDS", 0)

    async def _gateway(db_, *, model, messages, tools=None, stream=True):
        async def _gen():
            yield _json_sse({"content": "Hello"})
            yield _json_sse(_tool_call_delta("call_1", "clusters_delete", '{"cluster_id"'))
            # Simulate the /stop endpoint landing, from a different request,
            # while this stream is still flowing.
            conversation.stop_requested = True
            db.commit()
            yield _json_sse({"content": " world"})
            yield _json_sse({"content": " -- unreachable after stop"})
            yield b"data: [DONE]\n"

        return _gen()

    monkeypatch.setattr(assistant_service.litellm_client, "chat_completion", _gateway)

    _post_user_message(db, conversation)
    await assistant_service.run_turn(db, conversation.id, admin_user.id, "tok")

    msgs = _messages(db, conversation)
    assert [m.role for m in msgs] == ["user", "assistant"]
    assert msgs[-1].content == "Hello world"
    assert msgs[-1].tool_calls_json is None  # partial tool-call args dropped, not persisted
    assert _actions(db, conversation) == []
    db.refresh(conversation)
    assert conversation.stop_requested is False


@pytest.mark.asyncio
async def test_assistant_update_own_settings_end_to_end_via_resolve_action(db, conversation, admin_user, monkeypatch):
    """Not using fake_execute_tool here -- this exercises the real
    assistant_update_own_settings callable (assistant_tools.py), which opens
    its own SessionLocal() and mutates AssistantSettings/AssistantSkillEnablement,
    not just the orchestration loop's pause/resume bookkeeping.
    """
    gateway = _ScriptedGateway([
        [_tool_call_delta("call_1", "assistant_update_own_settings", '{"disable_domains": ["clusters"]}')],
    ])
    monkeypatch.setattr(assistant_service.litellm_client, "chat_completion", gateway)

    catalog = await assistant_tools.get_catalog(db)
    assert catalog["assistant_update_own_settings"].risk == assistant_tools.MUTATING
    assert "clusters_list" in catalog  # sanity: enabled before the change

    _post_user_message(db, conversation)
    await assistant_service.run_turn(db, conversation.id, admin_user.id, "tok-proposer")

    action = _actions(db, conversation)[0]
    assert action.status == "pending"
    assert action.tool_name == "assistant_update_own_settings"

    gateway._turns.append([{"content": "Done, cluster tools are now disabled."}])
    await assistant_service.resolve_action(db, action.id, admin_user.id, "tok-approver", approve=True)

    db.refresh(action)
    assert action.status == "executed"
    result = json.loads(action.result_json)
    assert result["applied"]["disabled_domains"] == ["clusters"]
    assert result["skipped_unknown"] == []

    settings_row = db.query(models.AssistantSettings).first()
    assert json.loads(settings_row.tool_domain_overrides_json) == {"clusters": False}

    # The next get_catalog(db) call reflects the change with no manual
    # reset_catalog_cache() -- catalog_version was bumped in the same commit.
    new_catalog = await assistant_tools.get_catalog(db)
    assert "clusters_list" not in new_catalog


@pytest.mark.asyncio
async def test_assistant_update_own_settings_reject_leaves_settings_untouched(db, conversation, admin_user, monkeypatch):
    gateway = _ScriptedGateway([
        [_tool_call_delta("call_1", "assistant_update_own_settings", '{"disable_domains": ["clusters"]}')],
    ])
    monkeypatch.setattr(assistant_service.litellm_client, "chat_completion", gateway)

    _post_user_message(db, conversation)
    await assistant_service.run_turn(db, conversation.id, admin_user.id, "tok-proposer")
    action = _actions(db, conversation)[0]

    gateway._turns.append([{"content": "Understood, leaving cluster tools enabled."}])
    await assistant_service.resolve_action(db, action.id, admin_user.id, "tok-rejector", approve=False)

    db.refresh(action)
    assert action.status == "rejected"

    settings_row = db.query(models.AssistantSettings).first()
    assert not settings_row.tool_domain_overrides_json

    catalog = await assistant_tools.get_catalog(db)
    assert "clusters_list" in catalog


@pytest.mark.asyncio
async def test_unknown_tool_name_gets_an_error_tool_message_not_a_crash(db, conversation, admin_user, monkeypatch, fake_execute_tool):
    gateway = _ScriptedGateway([
        [_tool_call_delta("call_1", "this_tool_does_not_exist", "{}")],
        [{"content": "Sorry, I could not do that."}],
    ])
    monkeypatch.setattr(assistant_service.litellm_client, "chat_completion", gateway)

    _post_user_message(db, conversation)
    await assistant_service.run_turn(db, conversation.id, admin_user.id, "tok")

    msgs = _messages(db, conversation)
    tool_reply = [m for m in msgs if m.role == "tool"][0]
    assert "Unknown tool" in json.loads(tool_reply.content)["error"]
    assert msgs[-1].content == "Sorry, I could not do that."


# --- system prompt navigation map (docs/README.md) ---------------------------


def test_system_prompt_includes_docs_index_start_here(db, monkeypatch, tmp_path):
    (tmp_path / "README.md").write_text(
        "# Docs\n\nintro\n\n## Start here\n\n| need | read |\n\n## Full index\n\n- other\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(assistant_service.catalog_paths, "get_docs_root", lambda: tmp_path)
    prompt = assistant_service._build_system_prompt(db)
    assert "## Platform navigation map (from docs/README.md)" in prompt
    assert "| need | read |" in prompt
    assert "Full index" not in prompt


def test_system_prompt_falls_back_without_docs(db, monkeypatch):
    monkeypatch.setattr(assistant_service.catalog_paths, "get_docs_root", lambda: None)
    prompt = assistant_service._build_system_prompt(db)
    assert prompt.endswith(assistant_service._NAV_MAP_UNAVAILABLE_NOTE)
