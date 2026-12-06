"""D3 part 2: feedback as evidence (record_response). No LLM is involved in weighing reactions."""

import json
from datetime import timedelta

import pytest

from src import clock, db
from src.contract import Episode, ReactionKind, ResponseMode, UserReaction
from src.llm import FakeLLM
from src.understanding import feedback, hypotheses, store
from src.understanding.service import Understanding

BASIS = "Overcommits most weeks (ep_1)."


@pytest.fixture
def env(tmp_path, frozen):
    store.create_participant("p_sam", "America/Los_Angeles", tmp_path)

    class Env:
        mirror = Understanding(tmp_path, llm=FakeLLM())
        turn = 0

        def conn(self):
            return store.open_participant("p_sam", tmp_path)

        def add(self, hid="h_1", confidence=3, status="active", basis=BASIS):
            c = self.conn()
            now = db.to_db_time(clock.now())
            with c:
                c.execute("INSERT INTO hypothesis (id, created_at, last_revised_at, type, category, content,"
                          " confidence, basis, supporting_evidence, status, superseded_by)"
                          " VALUES (?, ?, ?, 'pattern', 'work', 'Overcommits to avoid saying no.', ?, ?, ?, ?, ?)",
                          (hid, now, now, confidence, basis, '["ep_1"]', status,
                           "h_other" if status == "superseded" else None))
            c.close()

        def raise_it(self, hid="h_1", conversation="c_1"):
            """A turn in which Mirror raised `hid`."""
            self.turn += 1
            self.mirror.record_observation(Episode(
                id=f"ep_{self.turn}", participant_id="p_sam", conversation_id=conversation, turn_index=self.turn,
                user_text="I said yes to two more projects.", assistant_text="I wonder if saying no is hard?",
                response_mode=ResponseMode.OFFER_HYPOTHESIS, surfaced_item_ids=[hid], at=clock.now()))
            clock.advance(minutes=1)
            return f"ep_{self.turn}"

        def react(self, kind, words, hid="h_1", conversation="c_1", labeled_by="llm", at=None):
            r = UserReaction(kind=kind, user_words=words, conversation_id=conversation,
                             at=at or clock.now(), labeled_by=labeled_by)
            self.mirror.record_response("p_sam", hid, r)
            clock.advance(minutes=1)
            return r

        def item(self, hid="h_1"):
            c = self.conn()
            try:
                return hypotheses.get_hypothesis(c, hid)
            finally:
                c.close()

        def reactions(self, hid="h_1"):
            c = self.conn()
            try:
                return c.execute("SELECT * FROM reaction WHERE hypothesis_id = ? ORDER BY rowid", (hid,)).fetchall()
            finally:
                c.close()

        def revisions(self, hid="h_1"):
            c = self.conn()
            try:
                return [r for r in hypotheses.revisions(c, hid)]
            finally:
                c.close()

    return Env()


# --------------------------------------------------------------------------- U-002: rejection is evidence

def test_a_rejection_lowers_confidence_by_one_and_quotes_the_user(env):
    env.add(confidence=3)
    ep = env.raise_it()
    env.react(ReactionKind.REJECTED, "that's not it")
    h = env.item()
    assert (h.status, h.confidence) == ("active", 2)                      # still there, still active
    assert h.basis.startswith(BASIS) and f'user rejected it when raised ({ep}): "that\'s not it"; confidence 3 -> 2.' in h.basis
    [rx] = env.reactions()
    assert (rx["kind"], rx["user_words"], rx["episode_id"], rx["labeled_by"]) == ("rejected", "that's not it", ep, "llm")
    revs = {r["field"]: r for r in env.revisions()}
    assert set(revs) == {"confidence", "basis"}                            # status is never touched
    assert (revs["confidence"]["old"], revs["confidence"]["new"]) == ("3", "2")
    assert (revs["confidence"]["trigger_kind"], revs["confidence"]["trigger_id"]) == ("reaction", rx["id"])


# --------------------------------------------------------------------------- U-008: a rejection never changes status

def test_repeated_rejections_never_retract_or_delete(env):
    env.add(confidence=2)
    env.raise_it()
    env.react(ReactionKind.REJECTED, "nope")
    env.raise_it()
    env.react(ReactionKind.REJECTED, "I said, that's not it")
    env.raise_it()
    env.react(ReactionKind.REJECTED, "stop")
    h = env.item()
    assert (h.status, h.confidence) == ("active", 1)                      # floor at SPECULATIVE
    assert "confidence already at the lowest level" in h.basis
    assert len(env.reactions()) == 3


def test_the_reactive_cycle_does_not_retract_after_rejections(env, tmp_path):
    """U-008: after two rejections, the next turn's pipeline (generation + evaluation) leaves the item active."""
    env.add(confidence=3)
    env.raise_it()
    env.react(ReactionKind.REJECTED, "no")
    env.raise_it()
    env.react(ReactionKind.REJECTED, "really, no")
    retract_everything = FakeLLM({"evaluate_hypotheses": lambda v: {"evaluations": [
        {"hypothesis_id": "h_1", "decision": "retract", "confidence": None, "basis": "User rejected it twice."}]}})
    env.mirror._llm = retract_everything
    env.raise_it(hid="h_none")
    assert (env.item().status, env.item().confidence) == ("active", 1)
    # nothing was proposed, so the evaluator wasn't even asked; and had it been, active items are off limits
    assert "evaluate_hypotheses" not in [c.prompt_name for c in retract_everything.calls]


# --------------------------------------------------------------------------- U-003 and the other kinds

@pytest.mark.parametrize("kind", [ReactionKind.DEFLECTED, ReactionKind.IGNORED, ReactionKind.UNCLEAR])
def test_deflected_ignored_unclear_are_recorded_and_lower_nothing(env, kind):
    env.add(confidence=3)
    env.raise_it()
    env.react(kind, "ha, or maybe I just like being busy")
    h = env.item()
    assert (h.confidence, h.basis) == (3, BASIS) and env.revisions() == []
    assert env.reactions()[0]["kind"] == kind.value


def test_partly_records_the_words_without_moving_confidence(env):
    env.add(confidence=3)
    env.raise_it()
    env.react(ReactionKind.PARTLY, "kind of, but it's more that work is chaotic")
    h = env.item()
    assert h.confidence == 3 and '"kind of, but it\'s more that work is chaotic".' in h.basis
    assert [r["field"] for r in env.revisions()] == ["basis"]


def test_acceptance_raises_one_level(env):
    env.add(confidence=3)
    env.raise_it()
    env.react(ReactionKind.ACCEPTED, "yeah, that's exactly it")
    assert env.item().confidence == 4


def test_established_needs_two_acceptances(env):
    env.add(confidence=4)
    env.raise_it()
    env.react(ReactionKind.ACCEPTED, "yes")
    assert env.item().confidence == 4                                     # one acceptance isn't "repeatedly"
    env.raise_it()
    env.react(ReactionKind.ACCEPTED, "yes, again, that's me")
    assert env.item().confidence == 5
    env.raise_it()
    env.react(ReactionKind.ACCEPTED, "yep")
    assert env.item().confidence == 5                                     # ceiling


# --------------------------------------------------------------------------- linking and safety

def test_the_reaction_links_to_the_latest_turn_that_raised_it(env):
    env.add()
    env.raise_it()
    second = env.raise_it()
    env.raise_it(hid="h_other")                                           # a later turn raising something else
    env.react(ReactionKind.DEFLECTED, "anyway")
    assert env.reactions()[0]["episode_id"] == second


def test_a_beliefs_view_click_needs_no_raising_turn(env):
    env.add(confidence=3)
    env.react(ReactionKind.REJECTED, "this is wrong", conversation="beliefs_view", labeled_by="user")
    [rx] = env.reactions()
    assert rx["episode_id"] is None and env.item().confidence == 2
    assert "from the beliefs view" in env.item().basis


def test_an_llm_label_without_a_stored_raise_is_refused_not_dropped(env):
    """The raising turn may still be in record_observation's background queue: the caller retries."""
    env.add()
    with pytest.raises(feedback.RaiseNotFound):
        env.react(ReactionKind.REJECTED, "that's not it")
    assert env.reactions() == [] and env.item().confidence == 3
    env.raise_it()
    env.react(ReactionKind.REJECTED, "that's not it")                     # the retry succeeds
    assert env.item().confidence == 2


def test_a_retried_reaction_is_counted_once(env):
    env.add(confidence=3)
    env.raise_it()
    r = env.react(ReactionKind.REJECTED, "that's not it")
    env.mirror.record_response("p_sam", "h_1", r)                         # the same reaction again
    assert env.item().confidence == 2 and len(env.reactions()) == 1


@pytest.mark.parametrize("status", ["retracted", "superseded"])
def test_a_reaction_to_an_inactive_item_is_recorded_but_weighs_nothing(env, status):
    env.add(hid="h_other")
    env.add(confidence=2, status=status, basis="Old (ep_1).")
    env.raise_it()
    env.react(ReactionKind.REJECTED, "still wrong")
    assert len(env.reactions()) == 1 and env.item().confidence == 2 and env.revisions() == []


def test_bad_inputs_are_refused(env):
    env.add()
    env.raise_it()
    with pytest.raises(LookupError):
        env.react(ReactionKind.REJECTED, "no", hid="h_missing")
    with pytest.raises(feedback.ReactionRejected):
        env.react(ReactionKind.REJECTED, "no", at=clock.now() + timedelta(days=1))
    with pytest.raises(store.UnknownParticipant):
        env.mirror.record_response("p_nobody", "h_1", UserReaction(
            kind=ReactionKind.REJECTED, user_words="no", conversation_id="c_1", at=clock.now()))
    assert env.reactions() == []
