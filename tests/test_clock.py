from datetime import datetime, timedelta, timezone

import pytest

from src import clock
from tests.conftest import T0


def test_defaults_to_real_utc_time():
    before = datetime.now(timezone.utc)
    t = clock.now()
    after = datetime.now(timezone.utc)
    assert before <= t <= after
    assert t.tzinfo is not None and t.utcoffset() == timedelta(0)
    assert not clock.is_frozen()


def test_freeze_holds_time_still(frozen):
    assert clock.now() == T0
    assert clock.now() == T0
    assert clock.is_frozen()


def test_freeze_converts_other_zones_to_utc():
    est = timezone(timedelta(hours=-5))
    t = clock.freeze(datetime(2026, 12, 1, 4, 0, tzinfo=est))
    assert t == T0 and t.utcoffset() == timedelta(0)


def test_advance_moves_frozen_time(frozen):
    assert clock.advance(days=3, hours=2) == T0 + timedelta(days=3, hours=2)
    assert clock.advance(timedelta(minutes=15)) == T0 + timedelta(days=3, hours=2, minutes=15)


def test_advance_while_ticking_adds_an_offset():
    real = datetime.now(timezone.utc)
    clock.advance(days=14)
    assert clock.now() - real >= timedelta(days=14)


def test_unfreeze_continues_from_frozen_moment(frozen):
    clock.advance(days=1)
    clock.unfreeze()
    t = clock.now()
    assert not clock.is_frozen()
    assert T0 + timedelta(days=1) <= t < T0 + timedelta(days=1, seconds=5)


def test_time_never_moves_backwards(frozen):
    with pytest.raises(ValueError):
        clock.advance(days=-1)
    with pytest.raises(ValueError):
        clock.advance(timedelta(days=1), hours=-25)
    assert clock.now() == T0


def test_naive_datetimes_are_rejected():
    with pytest.raises(ValueError):
        clock.freeze(datetime(2026, 12, 1, 9, 0))


def test_reset_returns_to_real_time(frozen):
    clock.advance(days=30)
    clock.reset()
    assert abs(clock.now() - datetime.now(timezone.utc)) < timedelta(seconds=5)
    assert not clock.is_frozen()
