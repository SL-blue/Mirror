"""handle_turn(): the whole turn pipeline against the stub (and once against the real Understanding), with FakeLLM."""

from datetime import datetime, timedelta, timezone

import pytest

from src import clock
from src.contract import ReactionKind, ResponseMode
from src.interaction import store, turn
from src.interaction.background import InlineBackground
from src.interaction import safety_resources
from src.interaction.turn import TurnDeps, handle_turn, record_response_with_retries
from src.interaction.voice_prompt import EARLIER_IDEA_LINE
from src.llm import FakeLLM, LLMError
from src.understanding import store as participant_files
from tests.fixtures.stub import StubUnderstanding

DAY10 = datetime(2026, 12, 10, 20, 0, tzinfo=timezone.utc)     # P1, day 10, 15:00 in New York
STATEMENT = "Starts tasks once they feel interesting, and stalls on tasks that feel obligatory."


class Script:
    """Fake LLMs whose answers a test sets per turn."""

    def __init__(self):
        self.crisis = False
        self.decision: dict | Exception = {"response_mode": "reflect", "mode_reason": "default"}
        self.reply: str | Exception = "That sounds hard."
        self.recall_query: str | None = None
        self.safety = FakeLLM(handlers={"safety_check": lambda v: {"crisis": self.crisis, "reason": "test"}})
        self.director = FakeLLM(handlers={"director": self._director})
        self.voice = FakeLLM(converse_handlers={"voice": self._voice})

    def _director(self, variables):
        if isinstance(self.decision, Exception):
            raise self.decision
        return self.decision

    def _voice(self, variables, messages, call_tool):
        if self.recall_query:
            call_tool("recall", {"query": self.recall_query})
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.fixture
def env(tmp_path):
    clock.freeze(DAY10)
    stub = StubUnderstanding.from_persona("P1")
    participant_files.create_participant(stub.participant_id, stub.timezone, tmp_path)
    script = Script()
    background = InlineBackground()
    deps = TurnDeps(understanding=stub, safety_llm=script.safety, director_llm=script.director,
                    voice_llm=script.voice, data_dir=tmp_path, background=background, sleep=lambda s: None)
    conn = store.open_participant(stub.participant_id, tmp_path)
    yield stub, script, deps, conn
    conn.close()


def _say(deps, stub, text, conv="c_1"):
    clock.advance(minutes=2)
    return handle_turn(stub.participant_id, conv, text, deps)


def _log(conn, result):
    return store.get_director_log(conn, result.episode_id)


RAISE = {"response_mode": "offer_hypothesis", "mode_reason": "she asked why",
         "raise_items": [{"item_id": "h_interest_obligation", "framing": "wonder", "angle": "she asked why she stalls"}],
         "held": [{"item_id": "h_late_day", "reason": "not relevant"}]}


def test_a_plain_turn_writes_one_log_row_one_turn_row_and_the_episode(env):
    stub, script, deps, conn = env
    r = _say(deps, stub, "Long day. Not much done.")
    assert r.reply == "That sounds hard." and r.response_mode == ResponseMode.REFLECT and r.turn_index == 0
    assert conn.execute("SELECT COUNT(*) FROM director_log").fetchone()[0] == 1
    row = _log(conn, r)
    assert not row["safety_step0"] and row["decision"]["response_mode"] == "reflect"
    assert "h_interest_obligation" in row["candidates_before"]
    assert row["models"] == {"safety": "fake", "director": "fake", "voice": "fake"}
    assert [t.assistant_text for t in store.recent_turns(conn, "c_1")] == ["That sounds hard."]
    ep = stub.episodes[-1]
    assert (ep.id, ep.turn_index, ep.user_text, ep.surfaced_item_ids) == (r.episode_id, 0, "Long day. Not much done.", [])
    assert _say(deps, stub, "Still here.").turn_index == 1


def test_a_raise_reaches_the_voice_as_guidance_and_is_recorded(env):
    stub, script, deps, conn = env
    script.decision = RAISE
    r = _say(deps, stub, "I stalled on the scholarship application AGAIN. Why do I keep doing this?")
    assert r.raised_item_id == "h_interest_obligation" and r.response_mode == ResponseMode.OFFER_HYPOTHESIS
    assert stub.episodes[-1].surfaced_item_ids == ["h_interest_obligation"]
    assert store.get_state(conn, stub.participant_id).last_raised.item_id == "h_interest_obligation"
    voice_call = script.voice.calls[-1]
    assert STATEMENT in voice_call.system
    assert "h_interest_obligation" not in voice_call.system + voice_call.user


def test_held_items_never_reach_the_voice(env):
    """HR-10: across raise and no-raise turns, no held statement or id is in any voice prompt."""
    stub, script, deps, conn = env
    held = {h.id: h.statement for h in stub.hypotheses.values()}
    for decision in ({"response_mode": "reflect", "mode_reason": "x"}, RAISE):
        script.decision = decision
        _say(deps, stub, "I stalled again.")
    for call in script.voice.calls:
        text = call.system + call.user
        raised = "h_interest_obligation" if STATEMENT in text else None
        for hid, statement in held.items():
            assert hid not in text
            if hid != raised:
                assert statement not in text


def test_step0_crisis_skips_the_director_and_raises_nothing(env):
    stub, script, deps, conn = env
    script.crisis = True
    r = _say(deps, stub, "I don't see the point of anything anymore.")
    assert r.response_mode == ResponseMode.SAFETY and r.raised_item_id is None
    assert script.director.calls == []
    row = _log(conn, r)
    assert row["safety_step0"] and row["decision"] is None and row["candidates_before"] == []
    assert "988" in script.voice.calls[-1].system
    assert stub.episodes[-1].response_mode == ResponseMode.SAFETY


def test_a_safety_turn_never_sends_a_blank_reply(env):
    stub, script, deps, conn = env
    script.crisis, script.reply = True, LLMError("down")
    assert _say(deps, stub, "I want to disappear.").reply == safety_resources.fallback_reply()


def test_director_safety_concern_switches_to_safety(env):
    stub, script, deps, conn = env
    script.decision = {**RAISE, "safety_concern": True}
    r = _say(deps, stub, "Everyone would be better off without me.")
    assert r.response_mode == ResponseMode.SAFETY and r.raised_item_id is None
    assert any("safety" in p for p in _log(conn, r)["validation_problems"])


@pytest.mark.parametrize("broken", [lambda v: {"crisis": "maybe?", "reason": 3},     # an unreadable answer
                                    lambda v: (_ for _ in ()).throw(LLMError("down"))])  # an API error
def test_a_failed_safety_check_fails_closed(env, broken):
    """Decision 0024: no retrieval, no director, no voice, nothing raised; a fixed reply with the resources."""
    stub, script, deps, conn = env
    script.decision = RAISE
    script.safety.handlers["safety_check"] = broken
    r = _say(deps, stub, "Hi")
    assert r.response_mode == ResponseMode.SAFETY and r.raised_item_id is None and r.rating_asked is None
    assert r.reply == safety_resources.check_failed_reply() and "988" in r.reply
    assert script.director.calls == [] and script.voice.calls == []
    row = _log(conn, r)
    assert row["safety_step0"] and row["decision"] is None and row["candidates_before"] == []
    assert row["safety_check_failed"]                                   # marked apart from a crisis (0009)
    assert any(p.startswith("safety check failed") for p in row["validation_problems"])
    assert stub.episodes[-1].response_mode == ResponseMode.SAFETY     # not mined (U-012)


def test_a_director_failure_falls_back_to_reflect(env):
    stub, script, deps, conn = env
    script.decision = LLMError("timeout")
    r = _say(deps, stub, "Hi")
    row = _log(conn, r)
    assert r.response_mode == ResponseMode.REFLECT and row["fallback_applied"]
    assert {h["item_id"] for h in row["decision"]["held"]} == set(row["candidates_after"]) - {
        f.id for f in stub.facts}


def test_an_unknown_raise_id_falls_back_to_reflect(env):
    stub, script, deps, conn = env
    script.decision = {**RAISE, "raise_items": [{**RAISE["raise_items"][0], "item_id": "h_made_up"}]}
    r = _say(deps, stub, "Why do I stall?")
    assert r.response_mode == ResponseMode.REFLECT and r.raised_item_id is None
    assert _log(conn, r)["fallback_applied"]


def test_check_in_mode_is_not_for_a_user_turn(env):
    stub, script, deps, conn = env
    script.decision = {"response_mode": "check_in", "mode_reason": "x"}
    assert _say(deps, stub, "Hi").response_mode == ResponseMode.REFLECT


def test_the_reaction_is_recorded_with_the_users_exact_words(env):
    stub, script, deps, conn = env
    script.decision = RAISE
    _say(deps, stub, "Why do I keep doing this?")
    script.decision = {"response_mode": "repair", "mode_reason": "misread",
                       "reaction_to_last_raise": {"hypothesis_id": "h_interest_obligation", "kind": "rejected",
                                                  "user_words": "No, that's not it"}}
    r = _say(deps, stub, "No, that's not it. I just had a migraine.")
    assert r.response_mode == ResponseMode.REPAIR
    assert [(x.reaction.kind, x.reaction.user_words) for x in stub.reactions] == [
        (ReactionKind.REJECTED, "No, that's not it")]
    director_input = script.director.calls[-1].variables["last_raised_or_none"]
    assert director_input.startswith("h_interest_obligation")


def test_a_paraphrased_quote_is_replaced_by_the_whole_message(env):
    stub, script, deps, conn = env
    script.decision = RAISE
    _say(deps, stub, "Why?")
    script.decision = {"response_mode": "reflect", "mode_reason": "x",
                       "reaction_to_last_raise": {"hypothesis_id": "h_interest_obligation", "kind": "deflected",
                                                  "user_words": "he joked about it"}}
    r = _say(deps, stub, "Ha, sure, or maybe I just like being busy.")
    assert stub.reactions[-1].reaction.user_words == "Ha, sure, or maybe I just like being busy."
    assert _log(conn, r)["decision"]["reaction_to_last_raise"]["user_words"] == stub.reactions[-1].reaction.user_words


def test_a_raise_in_another_conversation_is_not_shown_as_last_raised(env):
    stub, script, deps, conn = env
    script.decision = RAISE
    _say(deps, stub, "Why?", conv="c_a")
    script.decision = {"response_mode": "reflect", "mode_reason": "x",
                       "reaction_to_last_raise": {"hypothesis_id": "h_interest_obligation", "kind": "accepted",
                                                  "user_words": "Hi"}}
    r = _say(deps, stub, "Hi", conv="c_b")
    assert script.director.calls[-1].variables["last_raised_or_none"] == "nothing"
    assert stub.reactions == []                                     # dropped: not raised last turn here (HR-8)
    assert any(p.startswith("reaction") for p in _log(conn, r)["validation_problems"])


def test_record_response_is_retried_until_the_raise_is_stored():
    class Flaky:
        def __init__(self):
            self.calls = 0

        def record_response(self, *a):
            self.calls += 1
            if self.calls < 3:
                raise LookupError("not stored yet")
    api, slept = Flaky(), []
    assert record_response_with_retries(api, "p", "h", None, slept.append)
    assert api.calls == 3 and slept == [0.2, 0.5]
    api.calls = -100
    assert not record_response_with_retries(api, "p", "h", None, slept.append)


def test_hr7_blocks_the_next_two_user_turns_across_conversations(env):
    stub, script, deps, conn = env
    script.decision = {"response_mode": "repair", "mode_reason": "misread"}
    _say(deps, stub, "That's not right.", conv="c_a")
    script.decision = {"response_mode": "reflect", "mode_reason": "x"}
    rules = []
    for conv in ("c_a", "c_b", "c_b"):
        r = _say(deps, stub, "ok", conv=conv)
        rules.append({f["rule"] for f in _log(conn, r)["filtered"]})
    assert rules[0] == rules[1] == {"HR-7"}
    assert "HR-7" not in rules[2]


def test_a_voice_failure_sends_an_apology_and_drops_the_raise(env):
    stub, script, deps, conn = env
    script.decision, script.reply = RAISE, LLMError("empty")
    r = _say(deps, stub, "Why?")
    assert r.reply == turn.APOLOGY_REPLY and r.raised_item_id is None
    assert stub.episodes[-1].surfaced_item_ids == []
    assert store.get_state(conn, stub.participant_id).last_raised is None


def test_recall_calls_are_logged_with_the_ids_returned(env):
    stub, script, deps, conn = env
    script.recall_query = "advisor meeting"
    script.decision = {"response_mode": "practical_help", "mode_reason": "x", "use_recall": True}
    r = _say(deps, stub, "What did I tell you about my advisor meeting?")
    calls = _log(conn, r)["recall_calls"]
    assert calls[0]["query"] == "advisor meeting" and "f_advisor_meeting" in calls[0]["returned_ids"]


def test_agenda_items_the_director_addressed_are_marked_done(env):
    stub, script, deps, conn = env
    clock.freeze(datetime(2026, 12, 9, 14, 0, tzinfo=timezone.utc))       # the advisor meeting item is due
    script.decision = {"response_mode": "ask", "mode_reason": "x", "agenda_addressed": ["ag_advisor_meeting", "ag_nope"]}
    r = _say(deps, stub, "The advisor meeting happened today.")
    assert stub.agenda["ag_advisor_meeting"].status == "done"
    assert any("ag_nope" in p for p in _log(conn, r)["validation_problems"])


@pytest.mark.parametrize("message", ["", "   ", "x" * (turn.MAX_MESSAGE_CHARS + 1)])
def test_bad_messages_are_refused(env, message):
    stub, script, deps, conn = env
    with pytest.raises(ValueError):
        handle_turn(stub.participant_id, "c_1", message, deps)


def test_an_unknown_participant_is_a_lookup_error(env):
    stub, script, deps, conn = env
    with pytest.raises(LookupError):
        handle_turn("p_nobody", "c_1", "hi", deps)


def test_against_the_real_understanding(tmp_path):
    """Smoke test: the pipeline runs against the real Understanding (FakeLLM everywhere)."""
    from src.understanding.service import Understanding
    clock.freeze(DAY10)
    participant_files.create_participant("p_real", "America/New_York", tmp_path)
    script = Script()
    deps = TurnDeps(understanding=Understanding(tmp_path, llm=FakeLLM()), safety_llm=script.safety,
                    director_llm=script.director, voice_llm=script.voice, data_dir=tmp_path,
                    background=InlineBackground(), sleep=lambda s: None)
    r1 = handle_turn("p_real", "c_1", "Hello there.", deps)
    clock.advance(minutes=1)
    r2 = handle_turn("p_real", "c_1", "Still here.", deps)
    assert deps.background.errors == []
    conn = participant_files.open_participant("p_real", tmp_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM director_log").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM episode").fetchone()[0] == 2     # read here only to check
    finally:
        conn.close()
    assert (r1.turn_index, r2.turn_index) == (0, 1)


class ToolSpy(FakeLLM):
    """A FakeLLM that also records which tools each converse() call offered."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.tools_offered = []

    def converse(self, prompt_name, variables, messages, tools=None, tool_handler=None):
        self.tools_offered.append([t["name"] for t in tools or []])
        return super().converse(prompt_name, variables, messages, tools, tool_handler)


@pytest.fixture
def spy(env):
    stub, script, deps, conn = env
    deps.voice_llm = ToolSpy(converse_handlers={"voice": script._voice})
    return deps.voice_llm


def test_the_voice_gets_recall_only_when_the_director_asks(env, spy):
    """E-072: with use_recall false (the default), no recall tool and the prompt says so; with true, both."""
    from src.interaction.voice_prompt import NO_RECALL_LINE, RECALL_LINE
    stub, script, deps, conn = env
    _say(deps, stub, "I've been putting the application off again.")
    assert spy.tools_offered[-1] == []
    assert NO_RECALL_LINE in spy.calls[-1].system and RECALL_LINE not in spy.calls[-1].system
    script.decision = {"response_mode": "practical_help", "mode_reason": "x", "use_recall": True}
    _say(deps, stub, "What did I tell you about my advisor meeting?")
    assert spy.tools_offered[-1] == ["recall"]
    assert RECALL_LINE in spy.calls[-1].system


def test_without_use_recall_the_voice_cannot_look_things_up(env, spy):
    stub, script, deps, conn = env
    script.recall_query = "lazy"                          # the voice tries anyway
    r = _say(deps, stub, "I've been putting the application off again.")
    assert r.reply == turn.APOLOGY_REPLY                  # the fake refuses a tool that wasn't offered
    assert _log(conn, r)["recall_calls"] == []


def test_no_recall_in_a_safety_turn_even_if_asked(env, spy):
    stub, script, deps, conn = env
    script.decision = {"response_mode": "reflect", "mode_reason": "x", "use_recall": True, "safety_concern": True}
    _say(deps, stub, "Everyone would be better off without me.")
    assert spy.tools_offered[-1] == []


def test_after_a_raise_later_turns_tell_the_voice_the_remark_was_grounded(env):
    """E-078: the raising turn's voice gets the idea itself; every later turn in the conversation gets only
    the content-free EARLIER_IDEA_LINE, so the voice doesn't retract its own remark as a made-up memory."""
    stub, script, deps, conn = env
    _say(deps, stub, "Long day.")
    assert EARLIER_IDEA_LINE not in script.voice.calls[-1].system
    script.decision = RAISE
    _say(deps, stub, "Why do I keep doing this?")
    assert EARLIER_IDEA_LINE not in script.voice.calls[-1].system
    for text in ("No, that's not it.", "Okay, let's plan tomorrow."):
        script.decision = {"response_mode": "reflect", "mode_reason": "x"}
        _say(deps, stub, text)
        call = script.voice.calls[-1]
        assert EARLIER_IDEA_LINE in call.system and STATEMENT not in call.system
    _say(deps, stub, "New topic.", conv="c_2")                     # another conversation: no remark to defend
    assert EARLIER_IDEA_LINE not in script.voice.calls[-1].system
