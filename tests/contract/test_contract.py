"""Contract tests in both directions (CLAUDE.md section 7): one suite, run against the fixture-backed stub
AND the real Understanding (with FakeLLM, seeded only through the contract). If the stub and the real side
disagree about anything the interaction side relies on, one of these fails.

Both sides hold persona P1 (Lin) or P2 (Sam) from tests/fixtures/personas/. Ids differ between the sides,
so items are looked up by statement, subject or description, never by a hard-coded id.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from src import clock
from src.contract import (AgendaItem, Confidence, ConversationState, Episode, EpisodeSnippet, HypothesisItem,
                          ReactionKind, RelevantContext, ResponseMode, SharedFact, UnderstandingAPI, UserReaction)
from tests.fixtures.seed_real import seed_persona
from tests.fixtures.stub import StubUnderstanding, load_persona

INTEREST = "Starts tasks once they feel interesting, and stalls on tasks that feel obligatory."
LATE = "Works best late in the day."
PROPOSED = "Finishes things only when a deadline is close."
AFTER_DAY_9 = datetime(2026, 12, 10, 2, 0, tzinfo=timezone.utc)      # Lin's day 9 evening, after her last episode


@dataclass
class Side:
    kind: str
    api: UnderstandingAPI
    participant_id: str
    raw: dict[str, Any]


def _make(kind: str, persona: str, tmp_path) -> Side:
    clock.freeze(datetime(2026, 11, 30, 12, tzinfo=timezone.utc))
    if kind == "stub":
        stub = StubUnderstanding.from_persona(persona)
        side = Side(kind, stub, stub.participant_id, load_persona(persona))
    else:
        seeded = seed_persona(persona, tmp_path)
        side = Side(kind, seeded.mirror, seeded.participant_id, seeded.raw)
    last = max(datetime.fromisoformat(e["at"]) for e in side.raw["episodes"])
    clock.advance(last + timedelta(hours=1) - clock.now())
    return side


@pytest.fixture(params=["stub", "real"])
def lin(request, tmp_path) -> Side:
    return _make(request.param, "P1", tmp_path)


@pytest.fixture(params=["stub", "real"])
def sam(request, tmp_path) -> Side:
    return _make(request.param, "P2", tmp_path)


def context(side: Side, min_confidence=Confidence.SPECULATIVE) -> RelevantContext:
    return side.api.get_relevant_context(ConversationState(
        participant_id=side.participant_id, conversation_id="c_test", current_message="hi", now=clock.now()),
        min_confidence)


def hyp(side: Side, statement: str) -> HypothesisItem | None:
    return next((i for i in context(side).items if i.kind == "hypothesis" and i.statement == statement), None)


def episode(side: Side, eid: str, conversation: str, turn: int, text: str, surfaced=(), mode=ResponseMode.REFLECT):
    return Episode(id=eid, participant_id=side.participant_id, conversation_id=conversation, turn_index=turn,
                   user_text=text, assistant_text="(reply)", response_mode=mode, surfaced_item_ids=list(surfaced),
                   at=clock.now())


# --------------------------------------------------------------------------- shape

def test_both_sides_satisfy_the_protocol(lin):
    for name in ("get_relevant_context", "recall", "record_observation", "record_response", "get_due_agenda",
                 "mark_agenda_done"):
        assert callable(getattr(lin.api, name)), name


def test_context_returns_contract_types_only(lin):
    ctx = context(lin)
    assert isinstance(ctx, RelevantContext)
    assert all(isinstance(i, (HypothesisItem, SharedFact)) for i in ctx.items)


# --------------------------------------------------------------------------- get_relevant_context

def test_only_active_items_highest_confidence_first(lin):
    items = [i for i in context(lin).items if i.kind == "hypothesis"]
    statements = [i.statement for i in items]
    assert INTEREST in statements and LATE in statements and PROPOSED not in statements
    assert [int(i.confidence) for i in items] == sorted((int(i.confidence) for i in items), reverse=True)
    interest = hyp(lin, INTEREST)
    assert interest.confidence == Confidence.MODERATE and interest.basis
    assert interest.sensitivity is not None and interest.sensitivity.types == ["self-image-touch"]
    assert hyp(lin, LATE).sensitivity is None


def test_min_confidence_filters(lin):
    moderate = context(lin, Confidence.MODERATE).items
    assert all(i.confidence >= Confidence.MODERATE for i in moderate if i.kind == "hypothesis")
    assert LATE not in [i.statement for i in moderate if i.kind == "hypothesis"]


def test_facts_come_back_with_the_context(lin):
    subjects = {i.subject for i in context(lin).items if i.kind == "fact"}
    assert {"thesis", "side project", "scholarship application", "advisor meeting"} <= subjects


def test_private_flag_crosses(sam):
    father = hyp(sam, "His father's expectations about his career are a source of strain.")
    assert father.private and set(father.sensitivity.types) == {"relationship-strain", "unresolved-emotional-territory"}
    assert any(i.kind == "fact" and i.subject == "father" and i.private for i in context(sam).items)


# --------------------------------------------------------------------------- recall

def test_recall_finds_facts_and_episodes_never_hypotheses(lin):
    found = lin.api.recall(lin.participant_id, "advisor meeting")
    assert found and all(isinstance(r, (SharedFact, EpisodeSnippet)) for r in found)
    assert any(isinstance(r, SharedFact) and r.subject == "advisor meeting" for r in found)
    assert any(isinstance(r, EpisodeSnippet) and "advisor" in r.excerpt.lower() for r in found)
    for q in ("interesting obligatory stalls", "works best late day"):        # words from hypotheses only
        assert not any(isinstance(r, HypothesisItem) for r in lin.api.recall(lin.participant_id, q))


def test_recall_with_no_match_is_empty(lin):
    assert lin.api.recall(lin.participant_id, "sister's wedding") == []


def test_recall_skips_safety_turns(lin):
    lin.api.record_observation(episode(lin, "ep_safety", "c_s", 0, "zebra crossing thoughts", mode=ResponseMode.SAFETY))
    assert lin.api.recall(lin.participant_id, "zebra") == []


# --------------------------------------------------------------------------- raises and reactions

def test_a_raise_appears_in_times_raised_with_no_reaction_yet(lin):
    item = hyp(lin, INTEREST)
    assert item.times_raised == []
    lin.api.record_observation(episode(lin, "ep_r1", "c_r", 0, "I stalled again", surfaced=[item.id],
                                       mode=ResponseMode.OFFER_HYPOTHESIS))
    raised = hyp(lin, INTEREST).times_raised
    assert len(raised) == 1 and raised[0].conversation_id == "c_r" and raised[0].reaction is None


def test_a_rejection_is_evidence_never_removal(lin):
    item = hyp(lin, INTEREST)
    lin.api.record_observation(episode(lin, "ep_r1", "c_r", 0, "I stalled again", surfaced=[item.id],
                                       mode=ResponseMode.OFFER_HYPOTHESIS))
    clock.advance(minutes=2)
    lin.api.record_response(lin.participant_id, item.id, UserReaction(
        kind=ReactionKind.REJECTED, user_words="No, I just hate forms.", conversation_id="c_r", at=clock.now()))
    after = hyp(lin, INTEREST)
    assert after is not None and after.id == item.id                         # still there
    assert after.confidence == Confidence.TENTATIVE                           # one level down
    assert "I just hate forms" in after.basis                                 # her words are in the basis
    assert after.times_raised[-1].reaction == ReactionKind.REJECTED
    assert after.times_raised[-1].user_words == "No, I just hate forms."


def test_a_reaction_before_its_raise_is_stored_is_a_lookup_error(lin):
    item = hyp(lin, INTEREST)
    with pytest.raises(LookupError):
        lin.api.record_response(lin.participant_id, item.id, UserReaction(
            kind=ReactionKind.DEFLECTED, user_words="ha", conversation_id="c_never", at=clock.now()))


def test_a_beliefs_view_click_needs_no_raise_and_is_not_a_raise(lin):
    item = hyp(lin, INTEREST)
    lin.api.record_response(lin.participant_id, item.id, UserReaction(
        kind=ReactionKind.REJECTED, user_words="this is wrong", conversation_id="beliefs-view", at=clock.now(),
        labeled_by="user"))
    after = hyp(lin, INTEREST)
    assert after.times_raised == [] and after.confidence == Confidence.TENTATIVE


def test_recording_the_same_episode_twice_is_harmless(lin):
    item = hyp(lin, INTEREST)
    ep = episode(lin, "ep_r1", "c_r", 0, "x", surfaced=[item.id], mode=ResponseMode.OFFER_HYPOTHESIS)
    lin.api.record_observation(ep)
    lin.api.record_observation(ep)
    assert len(hyp(lin, INTEREST).times_raised) == 1


# --------------------------------------------------------------------------- agenda

def _due(side, at):
    return side.api.get_due_agenda(side.participant_id, at)


def test_time_bounded_agenda_lifecycle(lin):
    before = datetime(2026, 12, 8, 21, tzinfo=timezone.utc)                   # Lin's day 8, before due_at
    assert [a.description for a in _due(lin, before)] == []
    due = _due(lin, clock.now())                                             # day 9 evening: due
    assert [a.description for a in due] == ["Ask how the advisor meeting went"]
    assert all(isinstance(a, AgendaItem) for a in due) and due[0].lifecycle_mode.value == "time-bounded"
    done = lin.api.mark_agenda_done(lin.participant_id, due[0].id)
    assert done.id == due[0].id and _due(lin, clock.now()) == []
    with pytest.raises(ValueError):
        lin.api.mark_agenda_done(lin.participant_id, due[0].id)              # already closed


def test_time_bounded_items_expire(lin):
    clock.advance(datetime(2026, 12, 11, 6, tzinfo=timezone.utc) - clock.now())
    assert _due(lin, clock.now()) == []


def test_persistent_agenda_moves_forward_when_addressed(sam):
    clock.advance(datetime(2026, 12, 20, 18, tzinfo=timezone.utc) - clock.now())
    due = [a for a in _due(sam, clock.now()) if a.description == "Ask how this week's plan is going"]
    assert len(due) == 1 and due[0].lifecycle_mode.value == "persistent"
    after = sam.api.mark_agenda_done(sam.participant_id, due[0].id)
    assert after.review_at == clock.now() + timedelta(days=7)
    assert due[0].id not in [a.id for a in _due(sam, clock.now())]
    assert due[0].id in [a.id for a in _due(sam, clock.now() + timedelta(days=7))]


def test_unknown_agenda_item_is_a_lookup_error(lin):
    with pytest.raises(LookupError):
        lin.api.mark_agenda_done(lin.participant_id, "ag_nothing")


def test_naive_now_is_refused(lin):
    with pytest.raises(ValueError):
        lin.api.get_due_agenda(lin.participant_id, datetime(2026, 12, 9, 14))


# --------------------------------------------------------------------------- participants

def test_unknown_participant_is_a_lookup_error(lin):
    with pytest.raises(LookupError):
        lin.api.recall("p_nobody", "advisor")
