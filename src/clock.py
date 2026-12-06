"""The simulated clock. Every part of Mirror reads the current time from here.

Never call datetime.now() anywhere else, and never use the database's clock
(CURRENT_TIMESTAMP, now()). Tests and the persona simulator move this clock to
check how behavior changes over time.

How it works:
- By default the clock follows real time (UTC), plus an offset that starts at zero.
- advance(...) moves time forward by adding to that offset, so "3 days later" keeps ticking.
- freeze(at) stops the clock at a fixed moment; advance(...) then moves the frozen moment.
- unfreeze() resumes ticking from the frozen moment; reset() goes back to plain real time.

All datetimes are timezone-aware. A naive datetime is rejected, because comparing naive
and aware datetimes breaks quietly in SQLite text columns.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

__all__ = ["now", "freeze", "unfreeze", "advance", "reset", "is_frozen"]

_lock = threading.Lock()   # APScheduler jobs read the clock from other threads
_offset = timedelta(0)
_frozen_at: datetime | None = None


def _real_now() -> datetime:
    # The one allowed call to datetime.now() in the codebase.
    return datetime.now(timezone.utc)


def _require_aware(at: datetime) -> datetime:
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("clock times must be timezone-aware (e.g. datetime(..., tzinfo=timezone.utc))")
    return at.astimezone(timezone.utc)


def now() -> datetime:
    """The current simulated time, in UTC."""
    with _lock:
        if _frozen_at is not None:
            return _frozen_at
        return _real_now() + _offset


def freeze(at: datetime | None = None) -> datetime:
    """Stop the clock at `at` (default: the current simulated time). Returns the frozen time."""
    global _frozen_at
    with _lock:
        if at is None:
            at = _frozen_at if _frozen_at is not None else _real_now() + _offset
        _frozen_at = _require_aware(at)
        return _frozen_at


def unfreeze() -> None:
    """Let the clock tick again, continuing from the frozen moment."""
    global _frozen_at, _offset
    with _lock:
        if _frozen_at is not None:
            _offset = _frozen_at - _real_now()
            _frozen_at = None


def advance(delta: timedelta | None = None, **kwargs: float) -> datetime:
    """Move the clock forward, e.g. advance(days=3) or advance(timedelta(hours=2)).

    Time never moves backwards: a negative step raises ValueError, because append-only
    tables (episodes, revisions, reactions) rely on timestamps that only increase.
    """
    global _frozen_at, _offset
    step = (delta or timedelta(0)) + timedelta(**kwargs)
    if step < timedelta(0):
        raise ValueError("the clock only moves forward")
    with _lock:
        if _frozen_at is not None:
            _frozen_at = _frozen_at + step
            return _frozen_at
        _offset = _offset + step
        return _real_now() + _offset


def reset() -> None:
    """Back to plain real time: no offset, not frozen. Tests call this between cases."""
    global _frozen_at, _offset
    with _lock:
        _frozen_at = None
        _offset = timedelta(0)


def is_frozen() -> bool:
    with _lock:
        return _frozen_at is not None
