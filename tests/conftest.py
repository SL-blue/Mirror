from datetime import datetime, timezone

import pytest

from src import clock, db, llm

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _reset_clock():
    """Every test starts on real time and leaves the clock as it found it."""
    clock.reset()
    yield
    clock.reset()


@pytest.fixture(autouse=True)
def _no_real_claude(monkeypatch):
    """Unit tests never call the Claude API. Creating a real client fails the test outright
    (pytest.fail is not an Exception, so code that catches and logs errors can't swallow it)."""
    def refuse(self):
        pytest.fail("a unit test tried to create a real Claude client; pass llm=FakeLLM(...) instead")
    monkeypatch.setattr(llm.ClaudeLLM, "_get_client", refuse)


@pytest.fixture
def frozen():
    """The clock frozen at T0 (2026-12-01 09:00 UTC)."""
    return clock.freeze(T0)


@pytest.fixture
def conn(tmp_path, frozen):
    """A fresh, fully migrated participant file in a temp folder."""
    c = db.open_participant_db(tmp_path / "p_test.sqlite")
    yield c
    c.close()
