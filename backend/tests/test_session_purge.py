import datetime as dt

import pytest

from app import models
from app.services import auth_service

PREFIX = "purge-"


def _add(db, sid, *, expires_in):
    now = dt.datetime.now(dt.timezone.utc)
    db.add(
        models.Session(
            id=PREFIX + sid,
            user_sub="u",
            username="u",
            role="admin",
            access_token="a",
            refresh_token="r",
            access_token_expires_at=now,
            expires_at=now + expires_in,
        )
    )
    db.commit()


def _ids(db):
    db.expire_all()
    return {s.id for s in db.query(models.Session).filter(models.Session.id.like(PREFIX + "%")).all()}


@pytest.fixture(autouse=True)
def _clean(db):
    yield
    db.rollback()
    db.query(models.Session).filter(models.Session.id.like(PREFIX + "%")).delete(synchronize_session=False)
    db.commit()
    auth_service._refresh_locks.clear()
    auth_service._refresh_backoff_until.clear()


def test_purge_removes_only_expired_sessions(db):
    _add(db, "old", expires_in=-dt.timedelta(days=150))
    _add(db, "just-expired", expires_in=-dt.timedelta(seconds=5))
    _add(db, "live", expires_in=dt.timedelta(hours=3))

    removed = auth_service.purge_expired_sessions(db)

    assert removed >= 2
    assert _ids(db) == {PREFIX + "live"}


def test_purge_frees_refresh_state_of_removed_sessions(db):
    _add(db, "old", expires_in=-dt.timedelta(days=1))
    _add(db, "live", expires_in=dt.timedelta(hours=3))
    auth_service._refresh_lock(PREFIX + "old")
    auth_service._refresh_lock(PREFIX + "live")
    auth_service._refresh_backoff_until[PREFIX + "old"] = 1.0

    auth_service.purge_expired_sessions(db)

    assert PREFIX + "old" not in auth_service._refresh_locks
    assert PREFIX + "old" not in auth_service._refresh_backoff_until
    assert PREFIX + "live" in auth_service._refresh_locks


def test_purge_with_nothing_expired_is_a_noop(db):
    _add(db, "live", expires_in=dt.timedelta(hours=3))
    auth_service.purge_expired_sessions(db)
    assert auth_service.purge_expired_sessions(db) == 0
    assert _ids(db) == {PREFIX + "live"}


def test_creating_a_session_purges_expired_ones(db):
    _add(db, "old", expires_in=-dt.timedelta(days=30))

    sid = auth_service.create_session(
        db,
        user_sub="u2",
        username="u2",
        email=None,
        role="admin",
        access_token="a",
        refresh_token="r",
        access_token_expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=60),
    )
    try:
        assert PREFIX + "old" not in _ids(db)
        assert auth_service.get_session(db, sid) is not None
    finally:
        auth_service.revoke_session(db, sid)


def test_purge_failure_never_blocks_login(db, monkeypatch):
    def boom(_db):
        raise RuntimeError("db hiccup")

    monkeypatch.setattr(auth_service, "purge_expired_sessions", boom)

    sid = auth_service.create_session(
        db,
        user_sub="u3",
        username="u3",
        email=None,
        role="admin",
        access_token="a",
        refresh_token="r",
        access_token_expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=60),
    )
    try:
        assert auth_service.get_session(db, sid) is not None
    finally:
        auth_service.revoke_session(db, sid)
