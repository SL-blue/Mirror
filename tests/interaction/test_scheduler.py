"""Nightly reflection from the scheduler (decision 0022), with a recording fake in place of Understanding.reflect."""

from datetime import datetime, timedelta, timezone

import pytest

from src import clock
from src.interaction import scheduler, store
from src.interaction.background import InlineBackground
from src.interaction.turn import TurnDeps, turn_lock
from src.llm import FakeLLM
from src.understanding import store as participant_files
from tests.fixtures.stub import StubUnderstanding

NY = timezone(timedelta(hours=-5))


class Reflecting(StubUnderstanding):
    def reflect(self, participant_id):
        self.reflected = getattr(self, "reflected", []) + [(participant_id, clock.now())]


@pytest.fixture
def env(tmp_path):
    clock.freeze(datetime(2026, 12, 9, 12, tzinfo=NY))
    stub = Reflecting.from_persona("P1")
    participant_files.create_participant(stub.participant_id, stub.timezone, tmp_path)
    deps = TurnDeps(understanding=stub, safety_llm=FakeLLM(), director_llm=FakeLLM(), voice_llm=FakeLLM(),
                    data_dir=tmp_path, background=InlineBackground())
    return stub, deps


def _at(day, hour, minute=0):
    t = datetime(2026, 12, day, hour, minute, tzinfo=NY)
    clock.freeze(t)
    return t


def test_reflects_once_per_local_night(env):
    stub, deps = env
    pid = stub.participant_id
    assert scheduler.run_due_reflections(_at(9, 2, 45), deps, [pid]) == {pid: "not_now"}
    assert scheduler.run_due_reflections(_at(9, 3, 0), deps, [pid]) == {pid: "reflected"}
    assert scheduler.run_due_reflections(_at(9, 3, 15), deps, [pid]) == {pid: "done_tonight"}
    assert scheduler.run_due_reflections(_at(10, 3, 0), deps, [pid]) == {pid: "reflected"}
    assert len(stub.reflected) == 2


def test_never_during_a_turn_for_that_participant(env):
    stub, deps = env
    with turn_lock(stub.participant_id):
        assert scheduler.run_due_reflections(_at(9, 3), deps, [stub.participant_id]) == {stub.participant_id: "busy"}
    assert not getattr(stub, "reflected", [])


def test_the_stub_without_reflect_is_skipped(tmp_path):
    clock.freeze(datetime(2026, 12, 9, 3, tzinfo=NY))
    stub = StubUnderstanding.from_persona("P1")
    participant_files.create_participant(stub.participant_id, stub.timezone, tmp_path)
    deps = TurnDeps(understanding=stub, safety_llm=FakeLLM(), director_llm=FakeLLM(), voice_llm=FakeLLM(),
                    data_dir=tmp_path, background=InlineBackground())
    assert scheduler.run_due_reflections(clock.now(), deps, [stub.participant_id]) == {stub.participant_id: "unsupported"}


def test_the_scheduler_only_starts_when_asked(env, monkeypatch):
    _, deps = env
    monkeypatch.delenv("MIRROR_SCHEDULER", raising=False)
    assert scheduler.start(deps) is None
    monkeypatch.setenv("MIRROR_SCHEDULER", "1")
    sched = scheduler.start(deps)
    try:
        assert [j.id for j in sched.get_jobs()] == ["mirror-tick"]
    finally:
        sched.shutdown(wait=False)
