"""HR-10 and the voice prompt (prompts/voice.md v0.2): held items never reach the voice; no ids, no enums."""

from datetime import datetime, timezone

import pytest

from src.contract import ConversationState, ResponseMode
from src.interaction.director_schema import RaiseInstruction, scrub_ids
from src.interaction.store import Preferences
from src.interaction.voice_prompt import (EARLIER_IDEA_LINE, MODE_INSTRUCTIONS, NO_FACTS, OPENING_MESSAGE, build_voice_variables,
                                          find_hr10_leaks, recall_for_voice)
from src.llm import FakeLLM, load_prompt
from tests.fixtures.stub import StubUnderstanding

NOW = datetime(2026, 12, 10, 20, tzinfo=timezone.utc)
PREFS = Preferences("normal", "gentle", "on")


@pytest.fixture
def lin_items():
    stub = StubUnderstanding.from_persona("P1")
    ctx = stub.get_relevant_context(ConversationState(participant_id="p_lin", conversation_id="c", current_message="x", now=NOW))
    hyps = {i.id: i for i in ctx.items if i.kind == "hypothesis"}
    facts = {i.id: i for i in ctx.items if i.kind == "fact"}
    return hyps, facts


@pytest.mark.parametrize("name", ["voice", "director"])
def test_interaction_prompts_load(name):
    assert load_prompt(name).version.startswith("v")


def _render(variables):
    return load_prompt("voice").render(variables)


def test_voice_prompt_loads_and_every_placeholder_is_filled(lin_items):
    hyps, facts = lin_items
    v = build_voice_variables(ResponseMode.REFLECT, PREFS, "hi", [facts["f_scholarship"]])
    system, user = _render(v)
    assert "{{" not in system + user and user == "hi"
    assert MODE_INSTRUCTIONS[ResponseMode.REFLECT] in system


def test_hr10_held_items_never_appear_when_one_is_raised(lin_items):
    hyps, facts = lin_items
    raised = hyps["h_interest_obligation"]
    held = [h for k, h in hyps.items() if k != raised.id]
    instr = RaiseInstruction(item_id=raised.id, framing="wonder", angle="She just said she stalled again.")
    v = build_voice_variables(ResponseMode.OFFER_HYPOTHESIS, PREFS, "I stalled again", [facts["f_scholarship"]],
                              raise_=(instr, raised))
    system, user = _render(v)
    assert raised.statement in system
    assert find_hr10_leaks(system, user, held) == []
    for h in held:
        assert h.id not in system + user and h.statement not in system + user


def test_hr10_nothing_raised_means_no_belief_at_all(lin_items):
    hyps, _ = lin_items
    system, user = _render(build_voice_variables(ResponseMode.LISTEN, PREFS, "rough day"))
    assert find_hr10_leaks(system, user, hyps.values()) == []
    assert "One idea you may bring up" not in system and NO_FACTS in system


def test_hr10_the_check_catches_a_leak(lin_items):
    hyps, _ = lin_items
    leaky = f"Remember: {hyps['h_late_day'].statement} (h_late_day, MODERATE)"
    problems = find_hr10_leaks(leaky, "", [hyps["h_late_day"]])
    assert any("statement" in p for p in problems) and any("id h_late_day" in p for p in problems)
    assert any("MODERATE" in p for p in problems)


def test_no_ids_or_enums_reach_the_voice_even_from_the_basis(lin_items):
    hyps, _ = lin_items
    raised = hyps["h_interest_obligation"]                       # its basis cites ep_p1_2, ep_p1_4, ep_p1_7
    assert "ep_p1_2" in raised.basis
    v = build_voice_variables(ResponseMode.OFFER_HYPOTHESIS, PREFS, "x",
                              raise_=(RaiseInstruction(item_id=raised.id, framing="observe", angle="now"), raised))
    system, _ = _render(v)
    assert find_hr10_leaks(system, "", []) == []


def test_ids_in_the_angle_and_sensitivity_are_scrubbed(lin_items):
    hyps, _ = lin_items
    item = hyps["h_interest_obligation"].model_copy(update={"sensitivity": hyps["h_interest_obligation"].sensitivity
                                                            .model_copy(update={"description": "She called herself lazy (ep_p1_7)."})})
    instr = RaiseInstruction(item_id=item.id, framing="wonder", angle="Like the stall she described (ep_p1_9, ep_p1_7).")
    v = build_voice_variables(ResponseMode.OFFER_HYPOTHESIS, PREFS, "x", raise_=(instr, item))
    system, user = _render(v)
    assert "ep_p1_" not in system and find_hr10_leaks(system, user, []) == []
    assert "Like the stall she described." in system and "She called herself lazy." in system


def test_the_conversation_history_is_never_checked(lin_items):
    """History is what was actually said: a quoted earlier raise, or a user writing "STRONG", is not a leak."""
    hyps, _ = lin_items
    held = hyps["h_late_day"]
    history = [{"role": "assistant", "content": f"I wonder if... {held.statement}"},
               {"role": "user", "content": "Ha, I'm STRONG-willed about my evenings. MODERATE coffee though."}]
    fake = FakeLLM(converse_handlers={"voice": lambda v, m, call: "Evenings it is."})
    fake.converse("voice", build_voice_variables(ResponseMode.REFLECT, PREFS, "anyway"), history)
    call = fake.calls[-1]
    assert "STRONG" in str(call.messages) and held.statement in str(call.messages)
    assert find_hr10_leaks(call.system, call.user, [held]) == []


def test_a_held_statement_or_id_in_the_built_prompt_is_a_leak(lin_items):
    hyps, _ = lin_items
    held = hyps["h_late_day"]
    assert find_hr10_leaks(f"Context: {held.statement}", "x", [held]) == [f"held item statement of {held.id} in the voice prompt"]
    assert f"held item id {held.id} in the voice prompt" in find_hr10_leaks("ok", f"see {held.id}", [held])
    assert find_hr10_leaks("Confidence: STRONG", "x", []) == ["enum label STRONG in the voice prompt"]


def test_scrub_ids():
    assert scrub_ids("Seen twice (ep_14, ep_19). No counter-examples.") == "Seen twice. No counter-examples."
    assert scrub_ids("Said so (ep_3).") == "Said so."


def test_checkin_and_opening_message():
    v = build_voice_variables(ResponseMode.CHECK_IN, PREFS, None, checkin_description="Ask how the advisor meeting went")
    system, user = _render(v)
    assert "advisor meeting" in system and user == OPENING_MESSAGE


def test_preferences_change_the_style_line_only():
    gentle = build_voice_variables(ResponseMode.REFLECT, Preferences("normal", "gentle", "on"), "x")
    direct = build_voice_variables(ResponseMode.REFLECT, Preferences("normal", "direct", "on"), "x")
    assert gentle["preference_instructions"] != direct["preference_instructions"]
    assert {k for k in gentle if gentle[k] != direct[k]} == {"preference_instructions"}


def test_guards(lin_items):
    hyps, _ = lin_items
    item = hyps["h_interest_obligation"]
    instr = RaiseInstruction(item_id=item.id, framing="wonder", angle="x")
    with pytest.raises(ValueError):
        build_voice_variables(ResponseMode.REFLECT, PREFS, "x", raise_=(instr, item))
    with pytest.raises(ValueError):
        build_voice_variables(ResponseMode.OFFER_HYPOTHESIS, PREFS, "x",
                              raise_=(RaiseInstruction(item_id="h_other", framing="wonder", angle="x"), item))


def test_recall_results_reach_the_voice_without_ids():
    stub = StubUnderstanding.from_persona("P1")
    shown, ids = recall_for_voice(stub.recall("p_lin", "advisor meeting"))
    assert "f_advisor_meeting" in ids and "ep_p1_5" in ids
    assert find_hr10_leaks(str(shown), "", []) == []        # code-built text, checked the same way


def test_voice_runs_through_fake_converse_with_recall():
    stub = StubUnderstanding.from_persona("P1")
    calls = []

    def handler(name, tool_input):
        shown, ids = recall_for_voice(stub.recall("p_lin", tool_input["query"]))
        calls.append(ids)
        return shown

    def reply(variables, messages, call_tool):
        found = call_tool("recall", {"query": "advisor meeting"})
        return f"You said: {found[0]['fact']}"

    from src.interaction.voice_prompt import RECALL_TOOL
    fake = FakeLLM(converse_handlers={"voice": reply})
    out = fake.converse("voice", build_voice_variables(ResponseMode.PRACTICAL_HELP, PREFS, "when is my meeting?",
                                                  recall_offered=True),
                        [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}],
                        [RECALL_TOOL], handler)
    assert "December 8" in out.text and calls and out.prompt_version == load_prompt("voice").version


# --------------------------------------------------------------------------- E-074 (decision 0019)

def _quoting(item):
    return item.model_copy(update={"statement": 'Calls herself "lazy" when she stalls on obligatory tasks.'})


def test_e074_a_quoted_word_they_havent_used_today_is_named_as_off_limits(lin_items):
    hyps, _ = lin_items
    item = _quoting(hyps["h_interest_obligation"])
    instr = RaiseInstruction(item_id=item.id, framing="wonder", angle="she stalled again")
    v = build_voice_variables(ResponseMode.OFFER_HYPOTHESIS, PREFS, "I stalled again.", [], (instr, item),
                              their_words=["I stalled again."])
    assert 'They haven\'t said "lazy" in this conversation, so don\'t use that word yourself.' in v["raise_block"]
    v = build_voice_variables(ResponseMode.OFFER_HYPOTHESIS, PREFS, "ugh", [], (instr, item),
                              their_words=["I'm so LAZY.", "ugh"])
    assert "don't use" not in v["raise_block"]


def test_e074_no_line_without_a_quote(lin_items):
    hyps, _ = lin_items
    item = hyps["h_late_day"]
    instr = RaiseInstruction(item_id=item.id, framing="wonder", angle="x")
    v = build_voice_variables(ResponseMode.OFFER_HYPOTHESIS, PREFS, "hi", [], (instr, item), their_words=["hi"])
    assert "don't use" not in v["raise_block"]


def test_a_checkin_opener_may_carry_a_raise(lin_items):
    hyps, _ = lin_items
    item = hyps["h_late_day"]
    instr = RaiseInstruction(item_id=item.id, framing="wonder", angle="x")
    v = build_voice_variables(ResponseMode.CHECK_IN, PREFS, None, [], (instr, item), checkin_description="Ask how it went")
    assert item.statement in v["raise_block"] and "may also bring up" in v["mode_instruction"]
    with pytest.raises(ValueError):
        build_voice_variables(ResponseMode.REFLECT, PREFS, "hi", [], (instr, item))


def test_an_earlier_raise_gets_the_content_free_line_and_nothing_else(lin_items):
    """E-078: the voice is told an earlier remark was grounded, without anything about the idea (HR-10)."""
    hyps, _ = lin_items
    with_line = build_voice_variables(ResponseMode.REFLECT, PREFS, "ok", earlier_idea_in_history=True)
    without = build_voice_variables(ResponseMode.REFLECT, PREFS, "ok")
    assert with_line["earlier_idea_block"] == EARLIER_IDEA_LINE and without["earlier_idea_block"] == ""
    system, user = _render(with_line)
    assert EARLIER_IDEA_LINE in system and "{{" not in system + user
    assert find_hr10_leaks(system, user, list(hyps.values())) == []


def test_no_earlier_idea_line_in_safety_mode():
    v = build_voice_variables(ResponseMode.SAFETY, PREFS, "x", earlier_idea_in_history=True)
    assert v["earlier_idea_block"] == ""
