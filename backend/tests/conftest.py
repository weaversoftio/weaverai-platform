"""Shared pytest fixtures for the WeaverAI backend tests.

Sets up environment variables the app expects and an isolated temporary
SQLite database so tests never touch the real ``weaverai.db``.
"""
import os
import tempfile

# Must be set before any ``app`` import: main.py reads CORS_ORIGINS at import time
# and database.py reads DATABASE_URL when the engine module is first imported.
os.environ.setdefault("CORS_ORIGINS", "*")
# dev_apps.router is only registered if this is set at import time (see main.py's
# ENABLE_DEV_MCP) — test_dev_apps_routes.py needs it live. Deliberately not
# ENABLE_DEV_MCP_AUTO_INSTALL: that would also fire the startup bootstrap's
# kubectl/Gitea/publish side effects against a fake test cluster.
os.environ.setdefault("ENABLE_DEV_MCP", "true")
# Same import-time story as ENABLE_DEV_MCP: main.py freezes SKILLS_ENABLED at
# import, so the /api/skills router only exists if this is set before that.
os.environ.setdefault("SKILLS_FLAG", "true")
# Ditto for the backup/dump/config-backup routers: main.py freezes BACKUP_ENABLED
# at import, so /api/database-dumps (and its /config diagnose+override routes)
# only exist if this is set first.
os.environ.setdefault("BACKUP_FLAG", "true")
# Same import-time story: main.py freezes ASSISTANT_ENABLED at import, so
# /api/assistant only exists if this is set first.
os.environ.setdefault("ASSISTANT_FLAG", "true")
# Same import-time story: main.py freezes APPPILOT_ENABLED at import, so
# /api/apppilot only exists if this is set first.
os.environ.setdefault("APPPILOT_FLAG", "true")

_tmp_db_fd, _tmp_db_path = tempfile.mkstemp(prefix="weaverai_test_", suffix=".db")
os.close(_tmp_db_fd)
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_db_path}"

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import SessionLocal, init_db, Base, get_db  # noqa: E402
from app import models  # noqa: E402,F401  # registers metadata
from app.main import app as fastapi_app  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _init_database():
    """Create all tables once for the test session."""
    init_db()
    yield
    try:
        os.unlink(_tmp_db_path)
    except OSError:
        pass


# Tables cleaned between tests so committed rows don't leak across tests.
_CLEAN_TABLES = [
    "database_dump_restores", "database_dumps", "dump_config_overrides",
    "restore_jobs", "backup_schedules", "app_backups", "backup_storage_targets",
    "inference_metric_samples", "inference_performance_issues", "inference_monitoring_settings",
    "model_import_operations",
    "app_deploy_events",
    "feedback", "sbom_documents", "sbom_scan_state", "sbom_secret_ignores",
    "k8s_posture_acceptances", "k8s_posture_snapshots", "k8s_netprobe_runs", "k8s_netprobe_state",
    "inference_deployments", "infrastructure_components", "clusters",
    # Children before parents: skill_attachments FKs owui_instances, which FKs
    # service_tokens. assistant_tasks also FKs service_tokens (and
    # assistant_conversations, below), so it must go before both.
    "skill_attachments", "assistant_tasks", "skill_entries", "owui_instances", "skill_source_repos",
    "service_tokens",
    # Children before parents: assistant_actions FKs assistant_messages, which
    # FKs assistant_conversations.
    "assistant_actions", "assistant_messages", "assistant_conversations", "assistant_settings",
    "assistant_skill_enablements", "platform_settings",
]


@pytest.fixture(autouse=True)
def _reset_assistant_catalog_cache():
    """The Platform Assistant's tool catalog cache is keyed on
    AssistantSettings.catalog_version (see assistant_tools.py) -- across
    tests that counter resets to 0 whenever the settings row is recreated
    (the `db` fixture truncates assistant_settings between tests), so a
    version number could coincidentally collide with a stale in-process
    cache entry from an earlier test and return the wrong catalog. Force a
    rebuild at the start of every test instead of relying on version numbers
    never colliding across the whole suite.
    """
    from app.services import assistant_tools

    assistant_tools.reset_catalog_cache()
    yield
    assistant_tools.reset_catalog_cache()


@pytest.fixture
def db() -> Session:
    """Provide a database session; truncate test tables afterwards."""
    from sqlalchemy import text

    from app.database import engine

    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()
        with engine.connect() as conn:
            for table in _CLEAN_TABLES:
                conn.execute(text(f"DELETE FROM {table}"))
            conn.commit()


@pytest.fixture
def db_session():
    """Isolated in-memory session for catalog/MCP routing tests."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    SessionMaker = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = SessionMaker()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture
def catalog_root(tmp_path):
    root = tmp_path / "apps"
    (root / "mcp").mkdir(parents=True)
    os.environ["WEAVERAI_CATALOG_ROOT"] = str(root)
    yield root
    os.environ.pop("WEAVERAI_CATALOG_ROOT", None)


@pytest.fixture
def generic_app_chart(catalog_root):
    """app_catalog.write_catalog_entry copies catalog_paths.get_generic_app_chart_path()
    into each entry dir — seed a fake packaged chart so that resolves under catalog_root."""
    chart_dir = catalog_root / "_shared" / "generic-app-chart"
    chart_dir.mkdir(parents=True, exist_ok=True)
    (chart_dir / "generic-app-chart-0.1.0.tgz").write_bytes(b"fake-chart-tgz")
    return chart_dir


@pytest.fixture
def mcp_sync_background(monkeypatch, db_session):
    """Make the MCP install background thread run inline against `db_session`.

    Production code deliberately opens its own `SessionLocal()` in the worker
    thread (the request-scoped session isn't thread-safe) — but `db_session` is
    an isolated in-memory DB per test, disconnected from the real `SessionLocal`
    engine. Without this, the "background" work would silently write to (and
    read from) a different database than the one `client` requests use.
    """
    from app.api import mcp as mcp_api

    monkeypatch.setattr(mcp_api, "SessionLocal", lambda: db_session)
    # The worker's `finally: db.close()` would tear down this shared session mid-request
    # (it's the same object the route handler's `db` dependency is using) — no-op it here;
    # production code opens its own dedicated session, so this is a test-only concern.
    monkeypatch.setattr(db_session, "close", lambda: None)

    class _ImmediateThread:
        def __init__(self, target=None, args=(), kwargs=None, daemon=None):
            self._target, self._args, self._kwargs = target, args, kwargs or {}

        def start(self):
            self._target(*self._args, **self._kwargs)

    monkeypatch.setattr(mcp_api.threading, "Thread", _ImmediateThread)


@pytest.fixture
def client(db_session, monkeypatch):
    def _override():
        try:
            yield db_session
        finally:
            pass
    fastapi_app.dependency_overrides[get_db] = _override
    # Bypass authz middleware for routing tests by short-circuiting auth.
    monkeypatch.setenv("WEAVERAI_DISABLE_AUTHZ", "1")
    return TestClient(fastapi_app)
