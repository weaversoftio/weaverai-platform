"""Tests for `app/services/assistant_task_poller.py`: the atomic claim query
(and that it actually prevents a double-claim on the same due row), and
`_fire_task`'s skipped_pending_approval short-circuit.

Uses the `db` fixture (a real file-backed SQLite session against the same
engine `app.database.SessionLocal` binds to -- see conftest.py) rather than
`db_session` (an isolated in-memory DB), since `assistant_task_poller`'s
`claim_task`/`_fire_task` open their own `SessionLocal()` internally and need
to see whatever this test already committed.
"""
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.fernet import Fernet

from app import models
from app.services import assistant_task_poller, registry_credentials_service


@pytest.fixture
def admin_user(db) -> models.User:
    role = db.query(models.Role).filter(models.Role.name == "admin").first()
    assert role is not None
    user = db.query(models.User).filter(models.User.role_id == role.id).first()
    assert user is not None
    return user


def _make_task(db, admin_user, *, due: bool = True, enabled: bool = True) -> models.AssistantTask:
    convo = models.AssistantConversation(user_id=admin_user.id)
    db.add(convo)
    db.commit()
    db.refresh(convo)

    now = datetime.now(timezone.utc)
    task = models.AssistantTask(
        name="test-task",
        prompt="hello",
        conversation_id=convo.id,
        created_by_user_id=admin_user.id,
        interval_seconds=60,
        enabled=enabled,
        next_run_at=now - timedelta(seconds=5) if due else now + timedelta(hours=1),
        claim_status="idle",
        service_token_encrypted="not-a-real-token",
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


def test_claim_task_second_attempt_gets_rowcount_zero(db, admin_user):
    task = _make_task(db, admin_user, due=True)

    assert assistant_task_poller.claim_task(db, task.id) is True
    db.refresh(task)
    assert task.claim_status == "running"
    assert task.claimed_by == assistant_task_poller.WORKER_ID

    # A second claim attempt on the same row (simulating a racing worker, or
    # this worker's own poll loop re-selecting a candidate it already won)
    # must not re-win the claim.
    assert assistant_task_poller.claim_task(db, task.id) is False


def test_claim_task_skips_disabled_task(db, admin_user):
    task = _make_task(db, admin_user, due=True, enabled=False)
    assert assistant_task_poller.claim_task(db, task.id) is False


def test_claim_task_skips_not_yet_due_task(db, admin_user):
    task = _make_task(db, admin_user, due=False)
    assert assistant_task_poller.claim_task(db, task.id) is False


def test_reclaim_expired_leases_resets_stuck_claim(db, admin_user, monkeypatch):
    task = _make_task(db, admin_user, due=True)
    assert assistant_task_poller.claim_task(db, task.id) is True
    db.refresh(task)
    # Simulate a lease that's well past expiry.
    task.claimed_at = datetime.now(timezone.utc) - timedelta(seconds=10_000)
    db.commit()

    monkeypatch.setattr(assistant_task_poller.settings, "assistant_task_lease_seconds", 900)
    assistant_task_poller._reclaim_expired_leases(db)

    db.refresh(task)
    assert task.claim_status == "idle"


def test_fire_task_skips_when_pending_action_outstanding(db, admin_user):
    task = _make_task(db, admin_user, due=True)
    assert assistant_task_poller.claim_task(db, task.id) is True
    db.refresh(task)
    claimed_at = task.claimed_at

    msg = models.AssistantMessage(
        conversation_id=task.conversation_id, role="assistant", content=None,
        tool_calls_json='[{"id": "call_1", "type": "function", "function": {"name": "clusters_delete", "arguments": "{}"}}]',
    )
    db.add(msg)
    db.commit()
    db.refresh(msg)
    db.add(models.AssistantAction(message_id=msg.id, tool_name="clusters_delete", arguments_json="{}", status="pending"))
    db.commit()

    assistant_task_poller._fire_task(task.id)

    db.refresh(task)
    assert task.last_run_status == "skipped_pending_approval"
    assert task.claim_status == "idle"
    assert task.claimed_by is None
    assert task.run_count == 1
    # Rescheduled from claimed_at (run start), not completion.
    assert task.next_run_at > claimed_at

    # No new user message was posted while the approval was outstanding.
    messages = (
        db.query(models.AssistantMessage)
        .filter(models.AssistantMessage.conversation_id == task.conversation_id)
        .all()
    )
    assert all(m.role != "user" for m in messages)


def test_fire_task_failed_when_token_decrypt_fails(db, admin_user, monkeypatch):
    monkeypatch.setenv("REGISTRY_CREDENTIALS_FERNET_KEY", Fernet.generate_key().decode())
    task = _make_task(db, admin_user, due=True)
    assert assistant_task_poller.claim_task(db, task.id) is True

    # service_token_encrypted is not a valid Fernet token for this key, so
    # decrypt_secret raises -- _fire_task must record failed, not crash.
    assistant_task_poller._fire_task(task.id)

    db.refresh(task)
    assert task.last_run_status == "failed"
    assert task.last_error
    assert task.claim_status == "idle"
    assert task.run_count == 1


def test_fire_task_succeeded_posts_prompt_and_runs_turn(db, admin_user, monkeypatch):
    monkeypatch.setenv("REGISTRY_CREDENTIALS_FERNET_KEY", Fernet.generate_key().decode())
    task = _make_task(db, admin_user, due=True)
    task.service_token_encrypted = registry_credentials_service.encrypt_secret("wpat_fake")
    db.commit()
    assert assistant_task_poller.claim_task(db, task.id) is True

    assistant_task_poller._fire_task(task.id)

    db.refresh(task)
    # No real LiteLLM gateway is installed in this test DB, so run_turn
    # doesn't raise -- it appends a "gateway unavailable" assistant message
    # and returns, which _fire_task counts as a successful tick.
    assert task.last_run_status == "succeeded"
    assert task.claim_status == "idle"
    assert task.run_count == 1

    messages = (
        db.query(models.AssistantMessage)
        .filter(models.AssistantMessage.conversation_id == task.conversation_id)
        .order_by(models.AssistantMessage.id.asc())
        .all()
    )
    assert [m.role for m in messages] == ["user", "assistant"]
    assert messages[0].content == "hello"
