"""HR-10 and the voice prompt (prompts/voice.md v0.2): held items never reach the voice; no ids, no enums."""

from datetime import datetime, timezone

import pytest

from src.contract import ConversationState, ResponseMode
from src.interaction.director_schema import RaiseInstruction, scrub_ids
from src.interaction.store import Preferences
from src.interaction.voice_prompt import (MODE_INSTRUCTIONS, NO_FACTS, OPENING_MESSAGE, build_voice_variables,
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


def test_history_may_quote_a_held_statement_but_not_ids_or_enums(lin_items):
    """An earlier raise or the user's own words can repeat a held belief; that is conversation, not a leak."""
    hyps, _ = lin_items
    held = hyps["h_late_day"]
    system, user = _render(build_voice_variables(ResponseMode.REFLECT, PREFS, "x"))
    quoting = [f"Mirror: I wonder if... {held.statement}", "User: yes, exactly, I work best late in the day"]
    assert find_hr10_leaks(system, user, [held], history=quoting) == []
    leaky_history = quoting + [f"(note {held.id}, TENTATIVE)"]
    problems = find_hr10_leaks(system, user, [held], history=leaky_history)
    assert any(f"held item id {held.id}" in p for p in problems) and any("TENTATIVE" in p for p in problems)
    assert not any("statement" in p for p in problems)


def test_a_held_statement_in_the_built_prompt_is_a_leak_even_with_history(lin_items):
    hyps, _ = lin_items
    held = hyps["h_late_day"]
    problems = find_hr10_leaks(f"Context: {held.statement}", "x", [held], history=["hello"])
    assert problems == [f"held item statement of {held.id} in the voice prompt"]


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
    assert find_hr10_leaks("", "", [], history=[str(shown)]) == []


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
    out = fake.converse("voice", build_voice_variables(ResponseMode.PRACTICAL_HELP, PREFS, "when is my meeting?"),
                        [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}],
                        [RECALL_TOOL], handler)
    assert "December 8" in out.text and calls and out.prompt_version == "v0.2"
