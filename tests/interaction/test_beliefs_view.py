"""The beliefs view (decision 0021) against both the stub and the real Understanding (FakeLLM): E-080, E-081."""

import pytest

from src import clock
from src.contract import Confidence
from src.interaction import beliefs_view
from src.interaction.store import Preferences
from tests.contract.test_contract import INTEREST, LATE, PROPOSED, _make, hyp

NORMAL = Preferences("normal", "gentle", "on")
LOW_INTEREST = "When she stalls, the task holds little interest for her; it isn't a lack of effort."


@pytest.fixture(params=["stub", "real"])
def lin(request, tmp_path):
    return _make(request.param, "P1", tmp_path)


def _statements(page):
    return {b.statement: b.how_sure for b in page.beliefs}


def test_e080_everyday_view_shows_only_what_disclosure_allows(lin):
    page = beliefs_view.everyday_view(lin.api, lin.participant_id, NORMAL, clock.now())
    # tender at MODERATE: shown; not tender at TENTATIVE: shown; tender at TENTATIVE: not; proposed: never
    assert _statements(page) == {INTEREST: "fairly sure", LATE: "a tentative guess"}
    assert page.note is None


def test_e080_light_and_none_preferences(lin):
    light = beliefs_view.everyday_view(lin.api, lin.participant_id, Preferences("light", "gentle", "on"), clock.now())
    assert _statements(light) == {INTEREST: "fairly sure"}
    none = beliefs_view.everyday_view(lin.api, lin.participant_id, Preferences("none", "gentle", "on"), clock.now())
    assert none.beliefs == [] and none.note


def test_e080_full_view_shows_every_active_belief_but_never_a_private_one(lin):
    full = {b.statement for b in beliefs_view.full_view(lin.api, lin.participant_id, clock.now())}
    assert full == {INTEREST, LATE, LOW_INTEREST} and PROPOSED not in full


def test_e080_a_private_belief_is_never_shown(tmp_path):
    side = _make("stub", "P1", tmp_path)
    side.api.set_item("h_interest_obligation", private=True)
    assert INTEREST not in _statements(beliefs_view.everyday_view(side.api, side.participant_id, NORMAL, clock.now()))
    assert INTEREST not in {b.statement for b in beliefs_view.full_view(side.api, side.participant_id, clock.now())}


@pytest.mark.parametrize("words", ["Mornings are fine for me, actually.", ""])
def test_e081_this_is_wrong_is_evidence_and_the_belief_stays(lin, words):
    item = hyp(lin, LATE)
    beliefs_view.mark_wrong(lin.api, lin.participant_id, NORMAL, item.id, words, clock.now())
    after = hyp(lin, LATE)
    assert after is not None and after.confidence == Confidence(int(item.confidence) - 1)
    assert after.times_raised == item.times_raised          # a click is not a raise (decision 0018)
    if words:
        assert words in after.basis


def test_e081_only_a_shown_belief_can_be_marked_wrong(lin):
    hidden = hyp(lin, LOW_INTEREST)
    with pytest.raises(LookupError):
        beliefs_view.mark_wrong(lin.api, lin.participant_id, NORMAL, hidden.id, "no", clock.now())
