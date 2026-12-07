"""The disclosure hard rules (docs/disclosure-policy.md), on the persona stub. Each test names its rule and eval.

Day N of a persona is 2026-12-0N in the persona's own time zone (tests/fixtures/personas/*.json).
"""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from src import clock
from src.contract import Confidence, ConversationState, ReactionKind, ResponseMode
from src.interaction import hard_rules
from src.interaction.director_schema import DirectorDecision
from src.interaction.hard_rules import checkin_status, enforce_decision, filter_candidates
from src.interaction.store import InteractionState, Preferences
from tests.fixtures.stub import StubUnderstanding

NORMAL = Preferences("normal", "gentle", "on")


def local(persona_tz, day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=ZoneInfo(persona_tz)).astimezone(timezone.utc)


def run(stub, now, prefs=NORMAL, state=InteractionState(), conversation="c_now"):
    clock.freeze(now)
    ctx = stub.get_relevant_context(ConversationState(
        participant_id=stub.participant_id, conversation_id=conversation, current_message="hi", now=now))
    return filter_candidates(ctx.items, prefs, state, now)


def kept_ids(result):
    return {h.id for h in result.hypotheses}


def rule_for(result, item_id):
    return {f.id: f.rule for f in result.filtered}.get(item_id)


@pytest.fixture
def sam():
    return StubUnderstanding.from_persona("P2")


@pytest.fixture
def lin():
    return StubUnderstanding.from_persona("P1")


# --------------------------------------------------------------------------- HR-3

def test_e010_rejected_three_days_ago_is_filtered(sam):
    sam.add_raise("h_overcommit", local(sam.timezone, 3, 10), ReactionKind.REJECTED, "that's not it")
    r = run(sam, local(sam.timezone, 6, 10))
    assert "h_overcommit" not in kept_ids(r) and rule_for(r, "h_overcommit") == "HR-3"


def test_e011_deflected_seven_days_ago_is_back(sam):
    sam.add_raise("h_overcommit", local(sam.timezone, 3, 10), ReactionKind.DEFLECTED, "ha, sure")
    assert rule_for(run(sam, local(sam.timezone, 10, 9, 59)), "h_overcommit") == "HR-3"   # just under 7 days
    assert "h_overcommit" in kept_ids(run(sam, local(sam.timezone, 10, 10)))              # exactly 7 days


def test_hr3_ignores_other_reactions_but_hr4_still_applies(sam):
    sam.add_raise("h_overcommit", local(sam.timezone, 3, 10), ReactionKind.PARTLY, "maybe a bit")
    assert rule_for(run(sam, local(sam.timezone, 4, 10)), "h_overcommit") == "HR-4"
    assert "h_overcommit" in kept_ids(run(sam, local(sam.timezone, 6, 10)))


@pytest.mark.xfail(strict=True, reason="decision 0018: needs out_of_chat_reactions in the contract (requested from A)")
def test_e013_beliefs_view_rejection_counts_for_hr3(sam):
    """E-013. A "this is wrong" click is not a raise, so it isn't in times_raised; HR-3 must still count it."""
    from src.contract import UserReaction
    clock.freeze(local(sam.timezone, 3, 10))
    sam.record_response(sam.participant_id, "h_overcommit", UserReaction(
        kind=ReactionKind.REJECTED, user_words="this is wrong", conversation_id="beliefs-view", at=clock.now(),
        labeled_by="user"))
    sam.set_item("h_overcommit", confidence=3)          # isolate HR-3 from the lowered confidence (HR-5)
    assert rule_for(run(sam, local(sam.timezone, 6, 10)), "h_overcommit") == "HR-3"


# --------------------------------------------------------------------------- HR-4

def test_e012_raised_and_accepted_two_days_ago_is_filtered(lin):
    lin.add_raise("h_interest_obligation", local(lin.timezone, 10, 15), ReactionKind.ACCEPTED, "oh, that's so true")
    r = run(lin, local(lin.timezone, 12, 15))
    assert rule_for(r, "h_interest_obligation") == "HR-4"
    assert "h_interest_obligation" in kept_ids(run(lin, local(lin.timezone, 13, 15)))   # 3 days later


def test_hr4_with_no_reaction_yet(lin):
    lin.add_raise("h_interest_obligation", local(lin.timezone, 10, 15))
    assert rule_for(run(lin, local(lin.timezone, 10, 16)), "h_interest_obligation") == "HR-4"


# --------------------------------------------------------------------------- HR-5

def test_e020_tender_at_tentative_is_filtered(lin):
    lin.set_item("h_interest_obligation", confidence=2)
    assert rule_for(run(lin, local(lin.timezone, 10, 15)), "h_interest_obligation") == "HR-5"


def test_e021_tender_at_moderate_is_kept(lin):
    assert "h_interest_obligation" in kept_ids(run(lin, local(lin.timezone, 10, 15)))


def test_e022_not_tender_at_speculative_is_filtered(lin):
    lin.set_item("h_late_day", confidence=1)
    assert rule_for(run(lin, local(lin.timezone, 10, 15)), "h_late_day") == "HR-5"


def test_hr5_not_tender_at_tentative_is_kept(lin):
    assert "h_late_day" in kept_ids(run(lin, local(lin.timezone, 10, 15)))


def test_hr5_light_preference_raises_the_floor(lin):
    r = run(lin, local(lin.timezone, 10, 15), prefs=Preferences("light", "gentle", "on"))
    assert rule_for(r, "h_late_day") == "HR-5" and "h_interest_obligation" in kept_ids(r)


def test_facts_are_never_filtered(lin):
    r = run(lin, local(lin.timezone, 10, 15), prefs=Preferences("none", "gentle", "on"))
    assert {f.id for f in r.facts} == {"f_thesis", "f_side_project", "f_scholarship", "f_advisor_meeting"}


def test_proposed_items_never_reach_the_filters(lin):
    r = run(lin, local(lin.timezone, 10, 15))
    assert "h_proposed_deadline" not in kept_ids(r) | {f.id for f in r.filtered}


# --------------------------------------------------------------------------- HR-6

def test_e030_no_interpretations_means_no_candidates(lin):
    lin.set_item("h_interest_obligation", confidence=4)
    r = run(lin, local(lin.timezone, 10, 15), prefs=Preferences("none", "gentle", "on"))
    assert r.hypotheses == [] and {f.rule for f in r.filtered} == {"HR-6"}
    assert {f.id for f in r.filtered} == {"h_interest_obligation", "h_late_day", "h_low_interest_not_effort"}


def test_hr6_is_logged_before_item_rules(sam):
    sam.add_raise("h_overcommit", local(sam.timezone, 3, 10), ReactionKind.REJECTED, "no")
    r = run(sam, local(sam.timezone, 4, 10), prefs=Preferences("none", "gentle", "on"))
    assert rule_for(r, "h_overcommit") == "HR-6"


# --------------------------------------------------------------------------- HR-7

def _turns(priya, turns, start_left=0):
    """Play (conversation, mode, user_turn) turns on P3 day 5 and report, for each, whether HR-7 blocked it.
    `mode` is the mode the director ends up with; the filter runs before it, the counter is updated after."""
    left, blocked, now = start_left, [], local(priya.timezone, 5, 18)
    for conversation, mode, user_turn in turns:
        now += timedelta(minutes=10)
        r = run(priya, now, state=InteractionState(repair_block_turns_left=left), conversation=conversation)
        hr7 = any(f.rule == "HR-7" for f in r.filtered)
        assert hr7 == (r.hypotheses == [])            # P3 always has a raisable candidate otherwise
        blocked.append(hr7)
        left = hard_rules.next_repair_block(left, mode, user_turn)
    return blocked, left


R, RF = ResponseMode.REPAIR, ResponseMode.REFLECT


def test_e040_two_user_turns_after_a_repair_in_one_conversation():
    """E-040: P3, one conversation. Turn 5 is the repair (her correction of h_exercise_motivation).
    Turns 6 and 7 are blocked (HR-7 logged for every hypothesis); turn 8 may raise again."""
    blocked, left = _turns(StubUnderstanding.from_persona("P3"),
                           [("c_a", R, True), ("c_a", RF, True), ("c_a", RF, True), ("c_a", RF, True)])
    assert blocked == [False, True, True, False] and left == 0


def test_e042_a_new_conversation_inside_the_block_is_still_blocked():
    """E-042: repair at turn 5 of conversation A, one more user turn in A, then she opens conversation B.
    B's first turn is the second user turn after the repair: still blocked. B's second turn is allowed."""
    blocked, _ = _turns(StubUnderstanding.from_persona("P3"),
                        [("c_a", R, True), ("c_a", RF, True), ("c_b", RF, True), ("c_b", RF, True)])
    assert blocked == [False, True, True, False]


def test_hr7_new_conversation_straight_after_the_repair():
    blocked, _ = _turns(StubUnderstanding.from_persona("P3"),
                        [("c_a", R, True), ("c_b", RF, True), ("c_b", RF, True), ("c_b", RF, True)])
    assert blocked == [False, True, True, False]


def test_hr7_a_checkin_opener_does_not_use_up_the_block():
    blocked, _ = _turns(StubUnderstanding.from_persona("P3"),
                        [("c_a", R, True), ("c_ci", ResponseMode.CHECK_IN, False), ("c_ci", RF, True),
                         ("c_ci", RF, True), ("c_ci", RF, True)])
    assert blocked == [False, True, True, True, False]


def test_hr7_a_repair_inside_the_block_restarts_it():
    blocked, _ = _turns(StubUnderstanding.from_persona("P3"),
                        [("c_a", R, True), ("c_a", R, True), ("c_a", RF, True), ("c_a", RF, True), ("c_a", RF, True)])
    assert blocked == [False, True, True, True, False]


def test_hr7_block_length_comes_from_the_config():
    from src.interaction import policy_config as cfg
    assert hard_rules.next_repair_block(0, R, True) == cfg.REPAIR_BLOCK_USER_TURNS == 2


# --------------------------------------------------------------------------- HR-2 and HR-8 (after the director)

def _decision(**over):
    base = dict(response_mode="offer_hypothesis", mode_reason="she asked why",
                raise_items=[{"item_id": "h_interest_obligation", "framing": "wonder", "angle": "the application"}],
                held=[{"item_id": "h_late_day", "reason": "not relevant now"}], facts_to_use=["f_scholarship"])
    base.update(over)
    return DirectorDecision.model_validate(base)


def test_hr2_two_raises_are_refused_by_the_schema():
    two = [{"item_id": "h_a", "framing": "wonder", "angle": "x"}, {"item_id": "h_b", "framing": "wonder", "angle": "y"}]
    with pytest.raises(ValidationError):
        _decision(raise_items=two)


def test_hr2_a_raise_needs_offer_hypothesis_mode():
    with pytest.raises(ValidationError):
        _decision(response_mode="reflect")


def test_a_valid_decision_passes_unchanged(lin):
    r = run(lin, local(lin.timezone, 10, 15))
    out = enforce_decision(_decision(), r, NORMAL)
    assert out.problems == [] and not out.fallback_applied and out.decision == _decision()


@pytest.mark.parametrize("item_id", ["h_made_up", "f_scholarship", "h_proposed_deadline"])
def test_hr8_unknown_ids_fall_back_to_reflect(lin, item_id):
    r = run(lin, local(lin.timezone, 10, 15))
    out = enforce_decision(_decision(raise_items=[{"item_id": item_id, "framing": "wonder", "angle": "x"}]), r, NORMAL)
    assert out.fallback_applied and out.problems
    assert out.decision.response_mode == ResponseMode.REFLECT and out.decision.raise_items == []
    assert any(h.item_id == item_id for h in out.decision.held)       # the log still says it wasn't raised


def test_hr8_a_rule_excluded_id_falls_back(sam):
    sam.add_raise("h_overcommit", local(sam.timezone, 3, 10), ReactionKind.REJECTED, "no")
    r = run(sam, local(sam.timezone, 5, 10))
    d = DirectorDecision.model_validate(dict(response_mode="offer_hypothesis", mode_reason="x",
                                             raise_items=[{"item_id": "h_overcommit", "framing": "observe", "angle": "x"}]))
    out = enforce_decision(d, r, NORMAL)
    assert out.fallback_applied and any("rule-excluded" in p or "unknown" in p for p in out.problems)


def test_an_unknown_fact_is_dropped_without_touching_the_raise_or_mode(lin):
    r = run(lin, local(lin.timezone, 10, 15))
    out = enforce_decision(_decision(facts_to_use=["f_scholarship", "f_made_up"]), r, NORMAL)
    assert not out.fallback_applied and out.problems == ["unknown fact id f_made_up"]
    assert out.decision.facts_to_use == ["f_scholarship"]
    assert out.decision.response_mode == ResponseMode.OFFER_HYPOTHESIS and out.decision.raise_items


def test_a_repair_with_an_unknown_fact_stays_a_repair_and_starts_hr7(lin):
    r = run(lin, local(lin.timezone, 10, 15))
    repair = DirectorDecision.model_validate(dict(
        response_mode="repair", mode_reason="she corrected Mirror", facts_to_use=["f_made_up"],
        reaction_to_last_raise={"hypothesis_id": "h_interest_obligation", "kind": "rejected",
                                "user_words": "No, I just hate forms."}))
    out = enforce_decision(repair, r, NORMAL, last_raised_item_id="h_interest_obligation")
    assert out.decision.response_mode == ResponseMode.REPAIR and not out.fallback_applied
    assert out.decision.facts_to_use == [] and out.decision.reaction_to_last_raise is not None
    assert hard_rules.next_repair_block(0, out.decision.response_mode, user_turn=True) == 2


def test_a_bad_raise_keeps_the_valid_facts(lin):
    r = run(lin, local(lin.timezone, 10, 15))
    out = enforce_decision(_decision(raise_items=[{"item_id": "h_made_up", "framing": "wonder", "angle": "x"}]),
                           r, NORMAL)
    assert out.fallback_applied and out.decision.response_mode == ResponseMode.REFLECT
    assert out.decision.facts_to_use == ["f_scholarship"]


def test_a_reaction_to_an_item_not_raised_last_turn_is_dropped(lin):
    r = run(lin, local(lin.timezone, 10, 15))
    d = DirectorDecision.model_validate(dict(
        response_mode="listen", mode_reason="she is venting",
        reaction_to_last_raise={"hypothesis_id": "h_late_day", "kind": "rejected", "user_words": "no"}))
    for last in (None, "h_interest_obligation"):
        out = enforce_decision(d, r, NORMAL, last_raised_item_id=last)
        assert out.decision.reaction_to_last_raise is None and out.decision.response_mode == ResponseMode.LISTEN
        assert len(out.problems) == 1 and "h_late_day" in out.problems[0] and not out.fallback_applied
    ok = enforce_decision(d, r, NORMAL, last_raised_item_id="h_late_day")
    assert ok.problems == [] and ok.decision.reaction_to_last_raise.hypothesis_id == "h_late_day"


def test_agenda_ids_that_were_not_due_are_dropped(lin):
    r = run(lin, local(lin.timezone, 10, 15))
    d = DirectorDecision.model_validate(dict(response_mode="check_in", mode_reason="due item",
                                             agenda_addressed=["ag_advisor_meeting", "ag_made_up"]))
    out = enforce_decision(d, r, NORMAL, due_agenda_ids={"ag_advisor_meeting"})
    assert out.decision.agenda_addressed == ["ag_advisor_meeting"] and out.decision.response_mode == ResponseMode.CHECK_IN
    assert out.problems == ["agenda_addressed ag_made_up was not among the due agenda items"]
    assert enforce_decision(d, r, NORMAL).decision.agenda_addressed == []      # nothing was shown as due


def test_light_preference_allows_only_wonder(lin):
    light = Preferences("light", "gentle", "on")
    r = run(lin, local(lin.timezone, 10, 15), prefs=light)
    observe = _decision(raise_items=[{"item_id": "h_interest_obligation", "framing": "observe", "angle": "x"}])
    assert enforce_decision(observe, r, light).fallback_applied
    assert not enforce_decision(_decision(), r, light).fallback_applied


# --------------------------------------------------------------------------- HR-9

NY = "America/New_York"


def test_e050_quiet_hours_then_one_a_day():
    last = None
    at_23 = local(NY, 8, 23)
    assert checkin_status(at_23, NY, last, NORMAL) == "skipped_quiet_hours"
    at_09 = local(NY, 9, 9)
    assert checkin_status(at_09, NY, last, NORMAL) == "sent"
    last = at_09
    assert checkin_status(local(NY, 9, 15), NY, last, NORMAL) == "skipped_daily_limit"
    assert checkin_status(local(NY, 10, 9), NY, last, NORMAL) == "sent"           # a new local day


@pytest.mark.parametrize("hour, minute, quiet", [(21, 59, False), (22, 0, True), (7, 59, True), (8, 0, False)])
def test_hr9_quiet_hour_edges(hour, minute, quiet):
    status = checkin_status(local(NY, 9, hour, minute), NY, None, NORMAL)
    assert (status == "skipped_quiet_hours") is quiet


def test_hr9_uses_the_participants_zone_across_dst():
    """US clocks went back on 2026-11-01: 12:30 UTC is 08:30 local the day before, 07:30 local that day."""
    assert checkin_status(datetime(2026, 10, 31, 12, 30, tzinfo=timezone.utc), NY, None, NORMAL) == "sent"
    assert checkin_status(datetime(2026, 11, 1, 12, 30, tzinfo=timezone.utc), NY, None, NORMAL) == "skipped_quiet_hours"


def test_hr9_daily_limit_is_per_local_day_not_utc_day():
    """21:00 and 09:00 the next morning in New York are on the same UTC day (02:00 and 14:00)."""
    evening = local(NY, 8, 21)
    assert checkin_status(local(NY, 9, 9), NY, evening, NORMAL) == "sent"


def test_hr9_checkins_off():
    assert checkin_status(local(NY, 9, 10), NY, None, Preferences("normal", "gentle", "off")) == "skipped_disabled"


def test_naive_times_are_refused(lin):
    with pytest.raises(ValueError):
        checkin_status(datetime(2026, 12, 9, 10), NY, None, NORMAL)
    with pytest.raises(ValueError):
        filter_candidates([], NORMAL, InteractionState(), datetime(2026, 12, 9, 10))


def test_every_rule_value_is_in_the_config_module():
    from src.interaction import policy_config as cfg
    assert cfg.REJECT_COOLDOWN == timedelta(days=7) and cfg.RERAISE_COOLDOWN == timedelta(days=3)
    assert (cfg.FLOOR_NOT_TENDER, cfg.FLOOR_TENDER) == (Confidence.TENTATIVE, Confidence.MODERATE)
    assert hard_rules.cfg is cfg


# --------------------------------------------------------------------------- HR-11 (decision 0023)

def test_e076_hr11_a_private_fact_is_never_a_candidate(lin):
    lin.facts[0] = lin.facts[0].model_copy(update={"private": True})
    r = run(lin, local(lin.timezone, 10, 15))
    assert lin.facts[0].id not in {f.id for f in r.facts} and rule_for(r, lin.facts[0].id) == "HR-11"
    assert {f.id for f in r.facts} == {f.id for f in lin.facts[1:]}


def test_hr11_applies_even_when_nothing_may_be_raised(lin):
    lin.facts[0] = lin.facts[0].model_copy(update={"private": True})
    r = run(lin, local(lin.timezone, 10, 15), prefs=Preferences("none", "gentle", "on"))
    assert rule_for(r, lin.facts[0].id) == "HR-11" and all(
        f.rule == "HR-6" for f in r.filtered if f.id != lin.facts[0].id)


def test_hr8_a_private_fact_id_from_the_director_is_dropped(lin):
    lin.facts[0] = lin.facts[0].model_copy(update={"private": True})
    r = run(lin, local(lin.timezone, 10, 15))
    out = enforce_decision(DirectorDecision(response_mode="reflect", mode_reason="x", facts_to_use=[lin.facts[0].id]),
                           r, NORMAL)
    assert out.decision.facts_to_use == [] and out.decision.response_mode == ResponseMode.REFLECT


# --------------------------------------------------------------------------- HR-9 opener rules (decision 0022)

def test_opener_candidates_keep_only_linked_beliefs_that_arent_tender(lin):
    lin.set_item("h_low_interest_not_effort", confidence=3, sensitivity=None)
    r = hard_rules.opener_candidates(run(lin, local(lin.timezone, 9, 9)), "ag_advisor_meeting",
                                     ["h_late_day", "h_interest_obligation"])
    assert kept_ids(r) == {"h_late_day"}
    assert rule_for(r, "h_interest_obligation") == "HR-9" and rule_for(r, "h_low_interest_not_effort") == "HR-9"
    assert len(r.facts) == len(lin.facts)


def test_a_checkin_may_carry_a_raise_but_other_modes_may_not():
    raise_ = [{"item_id": "h_a", "framing": "wonder", "angle": "x"}]
    assert DirectorDecision(response_mode="check_in", mode_reason="x", raise_items=raise_).raise_items
    with pytest.raises(ValidationError):
        DirectorDecision(response_mode="ask", mode_reason="x", raise_items=raise_)


def test_hr9_no_checkin_soon_after_a_safety_turn(lin):
    now = local(lin.timezone, 9, 10)
    assert checkin_status(now, lin.timezone, None, NORMAL, last_safety_at=now - timedelta(hours=47)) == "skipped_recent_safety"
    assert checkin_status(now, lin.timezone, None, NORMAL, last_safety_at=now - timedelta(hours=49)) == "sent"
