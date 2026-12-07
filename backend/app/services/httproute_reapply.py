"""Background, rate-limited re-apply of a component's httproute.yaml.

``ensure-httproute`` used to run ``kubectl apply`` on every "Open app" click just
to keep response-header filters in sync with the catalog. When the route already
resolves we now answer immediately and run that apply in the background, at most
once per component per cooldown window.
"""

import logging
import threading
import time
from typing import Callable, Dict, Set, Tuple

logger = logging.getLogger(__name__)

COOLDOWN_SECONDS = 600.0

_lock = threading.Lock()
_last_started: Dict[Tuple[str, str], float] = {}
_in_flight: Set[Tuple[str, str]] = set()


def schedule(key: Tuple[str, str], fn: Callable[[], None]) -> bool:
    """Run ``fn`` in a daemon thread unless ``key`` ran recently or is running.

    The cooldown starts when the run starts, so a failing apply is not retried
    on every click. Returns True if a run was started.
    """
    now = time.monotonic()
    with _lock:
        if key in _in_flight:
            return False
        last = _last_started.get(key)
        if last is not None and now - last < COOLDOWN_SECONDS:
            return False
        _in_flight.add(key)
        _last_started[key] = now

    def _run() -> None:
        try:
            fn()
        except Exception:  # background work must never raise
            logger.exception("Background httproute re-apply failed for %s", key)
        finally:
            with _lock:
                _in_flight.discard(key)

    threading.Thread(target=_run, name=f"httproute-reapply-{key[1]}", daemon=True).start()
    return True


def reset() -> None:
    """Forget all cooldowns (tests)."""
    with _lock:
        _last_started.clear()
        _in_flight.clear()
