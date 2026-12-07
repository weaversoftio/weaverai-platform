import asyncio
import inspect

from app import database, main
from app.config import settings


def test_pool_kwargs_for_file_sqlite_use_settings():
    kw = database._pool_kwargs("sqlite:///./x.db")
    assert kw == {
        "pool_size": settings.db_pool_size,
        "max_overflow": settings.db_max_overflow,
        "pool_timeout": settings.db_pool_timeout,
    }


def test_pool_kwargs_empty_for_in_memory_sqlite():
    assert database._pool_kwargs("sqlite://") == {}
    assert database._pool_kwargs("sqlite:///:memory:") == {}


def test_engine_pool_is_sized_from_settings():
    pool = database.engine.pool
    assert pool.size() == settings.db_pool_size
    assert pool._max_overflow == settings.db_max_overflow


def test_health_runs_on_event_loop():
    assert inspect.iscoroutinefunction(main.health)
    assert asyncio.run(main.health()) == {"status": "healthy"}
