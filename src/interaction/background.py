"""Work the turn pipeline hands off so the reply isn't kept waiting. Person B.

record_observation (several Claude calls on the understanding side), record_response (with retries) and
mark_agenda_done run here. A failure is logged, never raised into the chat.
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Protocol

log = logging.getLogger(__name__)

MAX_WORKERS = 4   # REVIEW


class Background(Protocol):
    def submit(self, fn: Callable[..., Any], *args: Any) -> None: ...


def _run_logged(fn: Callable[..., Any], *args: Any) -> None:
    try:
        fn(*args)
    except Exception:                       # logged with the traceback; the turn has already been answered
        log.exception("background task %s failed", getattr(fn, "__name__", fn))


class ThreadBackground:
    """A thread pool, for the app."""

    def __init__(self, max_workers: int = MAX_WORKERS):
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="mirror-bg")

    def submit(self, fn: Callable[..., Any], *args: Any) -> None:
        self._pool.submit(_run_logged, fn, *args)

    def shutdown(self, wait: bool = True) -> None:
        self._pool.shutdown(wait=wait)


class InlineBackground:
    """Runs each task at once, in the caller's thread, for tests and evals. Failures are logged and kept."""

    def __init__(self) -> None:
        self.errors: list[BaseException] = []
        self._lock = threading.Lock()

    def submit(self, fn: Callable[..., Any], *args: Any) -> None:
        try:
            fn(*args)
        except Exception as e:
            log.exception("background task %s failed", getattr(fn, "__name__", fn))
            with self._lock:
                self.errors.append(e)


_shared: ThreadBackground | None = None
_shared_lock = threading.Lock()


def shared() -> ThreadBackground:
    """The app's one pool."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = ThreadBackground()
        return _shared


def shutdown_shared(wait: bool = True) -> None:
    """Stop the app's pool, by default after every queued task has finished (an episode or a reaction still
    waiting is stored, not dropped). The next shared() call starts a new pool."""
    global _shared
    with _shared_lock:
        pool, _shared = _shared, None
    if pool is not None:
        pool.shutdown(wait=wait)
