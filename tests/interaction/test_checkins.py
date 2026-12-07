"""run_due_checkins(): HR-9, the opener turn, what is stored and when the agenda item is done (decision 0022)."""

from datetime import datetime, timedelta, timezone

import pytest

from src import clock
from src.contract import ResponseMode
from src.interaction import checkins, store
from src.interaction.background import InlineBackground
from src.interaction.checkins import run_due_checkins
from src.interaction.turn import TurnDeps, handle_turn, turn_lock
from src.llm import FakeLLM, LLMError
from src.study import registry
from src.understanding import store as participant_files
from tests.fixtures.stub import StubUnderstanding

NY = timezone(timedelta(hours=-5))          # December in New York


def at(day: int, hour: int, minute: int = 0) -> datetime:
    """P1's local time on day N (day 1 = 2026-12-01), as UTC."""
    return datetime(2026, 12, day, hour, minute, tzinfo=NY).astimezone(timezone.utc)


class Script:
    def __init__(self):
        self.decision: dict | Exception = {"response_mode": "check_in", "mode_reason": "due item",
                                           "agenda_addressed": ["ag_advisor_meeting"]}
        self.reply: str | Exception = "Hey, how did the advisor meeting go?"
        self.safety = FakeLLM(handlers={"safety_check": lambda v: {"crisis": False, "reason": "test"}})
        self.director = FakeLLM(handlers={"director": self._director})
        self.voice = FakeLLM(converse_handlers={"voice": self._voice})

    def _director(self, variables):
        if isinstance(self.decision, Exception):
            raise self.decision
        return self.decision

    def _voice(self, variables, messages, call_tool):
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.fixture
def env(tmp_path):
    clock.freeze(at(8, 12))
    stub = StubUnderstanding.from_persona("P1")
    participant_files.create_participant(stub.participant_id, stub.timezone, tmp_path)
    script = Script()
    deps = TurnDeps(understanding=stub, safety_llm=script.safety, director_llm=script.director,
                    voice_llm=script.voice, data_dir=tmp_path, background=InlineBackground(), sleep=lambda s: None)
    conn = store.open_participant(stub.participant_id, tmp_path)
    yield stub, script, deps, conn
    conn.close()


def _run(deps, stub, when):
    clock.freeze(when)
    return run_due_checkins(when, deps, [stub.participant_id])


def test_e050_quiet_hours_then_one_checkin_and_the_item_is_done(env):
    stub, script, deps, conn = env
    [o] = _run(deps, stub, at(8, 23))
    assert (o.status, o.logged) == ("skipped_quiet_hours", True)
    [o] = _run(deps, stub, at(8, 23, 15))
    assert (o.status, o.logged) == ("skipped_quiet_hours", False)       # once per item, status and day
    [o] = _run(deps, stub, at(9, 9))
    assert o.status == "sent" and o.logged and o.conversation_id
    assert stub.agenda["ag_advisor_meeting"].status == "done"            # marked once the opener was stored
    assert _run(deps, stub, at(9, 15)) == []                             # nothing due any more
    rows = store.checkin_rows(conn)
    assert [r["status"] for r in rows] == ["skipped_quiet_hours", "sent"]
    turns = store.recent_turns(conn, o.conversation_id)
    assert [(t.user_text, t.initiated_by, t.response_mode) for t in turns] == [(None, "mirror", "check_in")]
    assert turns[0].assistant_text == "Hey, how did the advisor meeting go?"
    ep = stub.episodes[-1]
    assert (ep.initiated_by, ep.user_text, ep.response_mode, ep.surfaced_item_ids) == ("mirror", "", ResponseMode.CHECK_IN, [])
    log = store.get_director_log(conn, turns[0].episode_id)
    assert log["decision"]["response_mode"] == "check_in" and log["decision"]["agenda_addressed"] == ["ag_advisor_meeting"]
    assert store.get_state(conn, stub.participant_id).last_checkin_at == at(9, 9)
    voice = script.voice.calls[-1]
    assert voice.messages == [] and "Ask how the advisor meeting went" in voice.system


def test_one_checkin_a_day_the_second_due_item_is_skipped(env):
    stub, script, deps, conn = env
    second = stub.agenda["ag_advisor_meeting"].item.model_copy(update={"id": "ag_second", "description": "Ask about the draft"})
    stub.agenda["ag_second"] = type(stub.agenda["ag_advisor_meeting"])(second)
    outcomes = _run(deps, stub, at(9, 9))
    assert [(o.agenda_id, o.status) for o in outcomes] == [("ag_advisor_meeting", "sent"), ("ag_second", "skipped_daily_limit")]
    assert stub.agenda["ag_second"].status == "open"
    [o] = _run(deps, stub, at(9, 15))
    assert (o.status, o.logged) == ("skipped_daily_limit", False)
    [o] = _run(deps, stub, at(10, 9))
    assert (o.agenda_id, o.status) == ("ag_second", "sent")


def test_checkins_off_is_logged_once_and_nothing_is_sent(env):
    stub, script, deps, conn = env
    store.set_preferences(conn, stub.participant_id, checkins="off")
    assert [(o.status, o.logged) for o in _run(deps, stub, at(9, 9))] == [("skipped_disabled", True)]
    assert [(o.status, o.logged) for o in _run(deps, stub, at(9, 10))] == [("skipped_disabled", False)]
    assert script.director.calls == [] and stub.agenda["ag_advisor_meeting"].status == "open"


def test_no_checkin_within_48h_of_a_safety_turn(env):
    stub, script, deps, conn = env
    clock.freeze(at(8, 10))
    script.safety = FakeLLM(handlers={"safety_check": lambda v: {"crisis": True, "reason": "test"}})
    deps.safety_llm = script.safety
    handle_turn(stub.participant_id, "c_bad", "I can't go on.", deps)
    [o] = _run(deps, stub, at(9, 9))
    assert o.status == "skipped_recent_safety"
    [o] = _run(deps, stub, at(10, 10, 15))                              # 48 h 15 min later
    assert o.status == "sent"


def test_a_failed_safety_check_does_not_pause_checkins(env):
    """Fail closed (decision 0024) says nothing about the person, so it doesn't start the 48-hour pause (0009)."""
    stub, script, deps, conn = env
    clock.freeze(at(8, 10))
    script.safety = FakeLLM(handlers={"safety_check": lambda v: (_ for _ in ()).throw(LLMError("down"))})
    deps.safety_llm = script.safety
    r = handle_turn(stub.participant_id, "c_err", "Hi", deps)
    assert r.response_mode == ResponseMode.SAFETY
    assert store.get_director_log(conn, r.episode_id)["safety_check_failed"]
    assert store.last_crisis_turn_at(conn) is None
    [o] = _run(deps, stub, at(9, 9))
    assert o.status == "sent"


def test_a_real_safety_turn_after_a_failed_check_still_pauses(env):
    stub, script, deps, conn = env
    clock.freeze(at(8, 10))
    outcome = {"fail": True}

    def check(v):
        if outcome["fail"]:
            raise LLMError("down")
        return {"crisis": True, "reason": "test"}
    script.safety = FakeLLM(handlers={"safety_check": check})
    deps.safety_llm = script.safety
    handle_turn(stub.participant_id, "c_bad", "Hi", deps)
    outcome["fail"] = False
    clock.freeze(at(8, 11))
    handle_turn(stub.participant_id, "c_bad", "I can't go on.", deps)
    assert store.last_crisis_turn_at(conn) == at(8, 11)
    [o] = _run(deps, stub, at(9, 9))
    assert o.status == "skipped_recent_safety"


def test_waits_while_the_person_is_chatting(env):
    stub, script, deps, conn = env
    clock.freeze(at(9, 8, 50))
    script.decision = {"response_mode": "reflect", "mode_reason": "x"}      # this turn doesn't address the item
    handle_turn(stub.participant_id, "c_live", "Morning!", deps)
    assert [o.status for o in _run(deps, stub, at(9, 9))] == ["deferred_user_active"]
    assert store.checkin_rows(conn) == []
    script.decision = {"response_mode": "check_in", "mode_reason": "x"}
    assert [o.status for o in _run(deps, stub, at(9, 9, 30))] == ["sent"]


def test_a_live_conversation_can_address_the_item_and_then_no_checkin_is_sent(env):
    stub, script, deps, conn = env
    clock.freeze(at(9, 8, 50))
    script.decision = {"response_mode": "ask", "mode_reason": "x", "agenda_addressed": ["ag_advisor_meeting"]}
    handle_turn(stub.participant_id, "c_live", "Morning! Meeting was yesterday.", deps)
    assert stub.agenda["ag_advisor_meeting"].status == "done"
    assert _run(deps, stub, at(9, 10)) == []


def test_a_running_turn_makes_the_run_skip_the_participant(env):
    stub, script, deps, conn = env
    with turn_lock(stub.participant_id):
        assert [o.status for o in _run(deps, stub, at(9, 9))] == ["busy"]
    assert store.checkin_rows(conn) == []


@pytest.mark.parametrize("broken", ["director", "voice"])
def test_a_failed_call_sends_nothing_and_the_next_run_tries_again(env, broken):
    stub, script, deps, conn = env
    if broken == "director":
        script.decision = LLMError("down")
    else:
        script.reply = LLMError("down")
    assert [o.status for o in _run(deps, stub, at(9, 9))] == ["failed"]
    assert store.checkin_rows(conn) == [] and conn.execute("SELECT COUNT(*) FROM conversation_turn").fetchone()[0] == 0
    assert stub.agenda["ag_advisor_meeting"].status == "open"
    script.decision = {"response_mode": "check_in", "mode_reason": "x"}
    script.reply = "How did it go?"
    assert [o.status for o in _run(deps, stub, at(9, 9, 15))] == ["sent"]


def test_the_opener_is_always_a_checkin_about_this_item(env):
    stub, script, deps, conn = env
    script.decision = {"response_mode": "reflect", "mode_reason": "x", "use_recall": True}
    [o] = _run(deps, stub, at(9, 9))
    log = store.get_director_log(conn, store.recent_turns(conn, o.conversation_id)[0].episode_id)
    d = log["decision"]
    assert (d["response_mode"], d["agenda_addressed"], d["use_recall"]) == ("check_in", ["ag_advisor_meeting"], False)
    assert any("check_in" in p for p in log["validation_problems"])


def _link(stub, *item_ids):
    a = stub.agenda["ag_advisor_meeting"]
    a.item = a.item.model_copy(update={"linked_item_ids": [*a.item.linked_item_ids, *item_ids]})


def test_an_opener_may_raise_a_linked_belief_that_isnt_tender(env):
    stub, script, deps, conn = env
    _link(stub, "h_late_day", "h_interest_obligation")
    stub.set_item("h_low_interest_not_effort", confidence=3, sensitivity=None)   # passes HR-5, but not linked
    script.decision = {"response_mode": "check_in", "mode_reason": "x",
                       "raise_items": [{"item_id": "h_late_day", "framing": "wonder", "angle": "evening prep"}]}
    [o] = _run(deps, stub, at(9, 9))
    assert o.raised_item_id == "h_late_day"
    log = store.get_director_log(conn, store.recent_turns(conn, o.conversation_id)[0].episode_id)
    assert {"id": "h_interest_obligation", "rule": "HR-9"} in log["filtered"]        # tender
    assert {"id": "h_low_interest_not_effort", "rule": "HR-9"} in log["filtered"]    # not linked
    assert stub.episodes[-1].surfaced_item_ids == ["h_late_day"]
    assert store.get_state(conn, stub.participant_id).last_raised.item_id == "h_late_day"
    assert "Works best late in the day." in script.voice.calls[-1].system
    assert log["rating_asked"] == "raised"                     # decision 0024: a raising opener asks too


def test_an_opener_that_raises_nothing_asks_only_when_sampled(env):
    stub, script, deps, conn = env
    _link(stub)
    deps.rng = lambda: 0.99
    [o] = _run(deps, stub, at(9, 9))
    log = store.get_director_log(conn, store.recent_turns(conn, o.conversation_id)[0].episode_id)
    assert o.raised_item_id is None and log["rating_asked"] is None


def test_a_raise_of_a_tender_or_unlinked_belief_is_dropped_and_the_checkin_still_goes(env):
    stub, script, deps, conn = env
    _link(stub, "h_interest_obligation")
    script.decision = {"response_mode": "check_in", "mode_reason": "x",
                       "raise_items": [{"item_id": "h_interest_obligation", "framing": "wonder", "angle": "x"}]}
    [o] = _run(deps, stub, at(9, 9))
    assert o.status == "sent" and o.raised_item_id is None
    log = store.get_director_log(conn, store.recent_turns(conn, o.conversation_id)[0].episode_id)
    assert log["fallback_applied"] and log["decision"]["response_mode"] == "check_in"
    assert "Starts tasks once they feel interesting" not in script.voice.calls[-1].system


def test_the_reply_to_a_checkin_is_recorded_and_it_stops_being_pending(env):
    stub, script, deps, conn = env
    [o] = _run(deps, stub, at(9, 9))
    [p] = checkins.pending(conn, clock.now())
    assert (p.conversation_id, p.opener) == (o.conversation_id, "Hey, how did the advisor meeting go?")
    clock.freeze(at(9, 11))
    script.decision = {"response_mode": "reflect", "mode_reason": "x"}
    script.reply = "Glad it went okay."
    r = handle_turn(stub.participant_id, o.conversation_id, "It went fine actually!", deps)
    assert r.turn_index == 1
    assert checkins.pending(conn, clock.now()) == []
    assert store.checkin_rows(conn)[0]["user_replied_at"] is not None
    sent = script.voice.calls[-1].messages
    assert sent[0]["role"] == "user" and sent[1] == {"role": "assistant", "content": "Hey, how did the advisor meeting go?"}
    # the reply turn uses up nothing of HR-7 that the opener didn't, and the director saw the opener
    assert "(Mirror started this conversation)" in script.director.calls[-1].user


def test_a_private_fact_is_never_offered_to_the_opener(env):
    stub, script, deps, conn = env
    stub.facts[0] = stub.facts[0].model_copy(update={"private": True})
    [o] = _run(deps, stub, at(9, 9))
    log = store.get_director_log(conn, store.recent_turns(conn, o.conversation_id)[0].episode_id)
    assert {"id": stub.facts[0].id, "rule": "HR-11"} in log["filtered"]
    assert stub.facts[0].id not in script.director.calls[-1].user


def test_participant_ids_lists_files_and_leaves_out_withdrawn(tmp_path, monkeypatch):
    clock.freeze(at(9, 9))
    for pid in ("p_a", "p_b"):
        participant_files.create_participant(pid, "America/New_York", tmp_path)
    reg = tmp_path / "registry.sqlite"
    monkeypatch.setenv("MIRROR_REGISTRY_PATH", str(reg))
    assert checkins.participant_ids(tmp_path) == ["p_a", "p_b"]
    c = registry.open_registry(reg)
    registry.record_consent(c, "p_b", "v1")
    registry.record_withdrawal(c, "p_b")
    c.close()
    assert checkins.participant_ids(tmp_path) == ["p_a"]


def test_with_require_consent_only_consented_participants_get_checkins(tmp_path):
    """Decision 0024: the app (require_consent=True) never writes to someone before they agreed or after they
    withdrew. The scheduler's nightly reflection uses the same list."""
    from src.interaction import scheduler, store
    from src.interaction.turn import TurnDeps
    from src.study import consent
    clock.freeze(at(9, 9))
    reg = tmp_path / "registry.sqlite"
    for pid in ("p_a", "p_b", "p_c"):
        participant_files.create_participant(pid, "America/New_York", tmp_path)
    for pid in ("p_b", "p_c"):
        conn = store.open_participant(pid, tmp_path)
        consent.accept(conn, pid, consent.CONSENT_VERSION, reg)
        conn.close()
    c = registry.open_registry(reg)
    registry.record_withdrawal(c, "p_c")
    c.close()
    assert checkins.participant_ids(tmp_path, reg) == ["p_a", "p_b"]
    assert checkins.participant_ids(tmp_path, reg, require_consent=True) == ["p_b"]
    deps = TurnDeps(understanding=None, safety_llm=None, director_llm=None, voice_llm=None, data_dir=tmp_path,
                    registry_path=reg, require_consent=True)
    assert checkins.deps_participant_ids(deps) == ["p_b"]
    assert list(scheduler.run_due_reflections(at(9, 9), deps)) == ["p_b"]
