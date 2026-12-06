"""D4: nightly reflection (decision 0015). The fake LLM plays the reflector; the code enforces the rules."""

import json
from datetime import timedelta

import pytest

from src import clock, db
from src.contract import ConversationState, Episode, ReactionKind, ResponseMode, UserReaction
from src.llm import FakeLLM
from src.understanding import agenda, hypotheses, store
from src.understanding.service import Understanding

TENDER = {"description": "She calls herself lazy here.", "types": ["self-image-touch"], "trajectory": "unclear"}


@pytest.fixture
def env(tmp_path, frozen):
    store.create_participant("p_ana", "America/Chicago", tmp_path)

    class Env:
        turn = 0
        decisions: list = []

        def __init__(self):
            self.llm = FakeLLM({"reflect": lambda v: {"decisions": self.decisions}})
            self.mirror = Understanding(tmp_path, llm=self.llm)

        def conn(self):
            return store.open_participant("p_ana", tmp_path)

        def hyp(self, hid, status="active", confidence=3, evidence=("ep_1",), sens=None, private=0):
            c = self.conn()
            now = db.to_db_time(clock.now())
            with c:
                c.execute("INSERT INTO hypothesis (id, created_at, last_revised_at, type, category, content,"
                          " confidence, basis, sensitivity, private, supporting_evidence, status)"
                          " VALUES (?, ?, ?, 'pattern', 'health-habits', ?, ?, ?, ?, ?, ?, ?)",
                          (hid, now, now, f"Statement {hid}.", confidence, f"Basis {hid} (ep_1).",
                           json.dumps(sens) if sens else None, private, json.dumps(list(evidence)), status))
            c.close()

        def say(self, text, surfaced=(), conversation="c_1"):
            self.turn += 1
            self.mirror.record_observation(Episode(
                id=f"ep_{self.turn}", participant_id="p_ana", conversation_id=conversation, turn_index=self.turn,
                user_text=text, assistant_text="ok", response_mode=ResponseMode.REFLECT,
                surfaced_item_ids=list(surfaced), at=clock.now()))
            clock.advance(hours=1)
            return f"ep_{self.turn}"

        def item(self, hid):
            c = self.conn()
            try:
                return hypotheses.get_hypothesis(c, hid)
            finally:
                c.close()

        def revisions(self, hid):
            c = self.conn()
            try:
                return hypotheses.revisions(c, hid)
            finally:
                c.close()

        def reflect(self, *decisions):
            self.decisions = list(decisions)
            return self.mirror.reflect("p_ana")

    return Env()


def retract(hid, *counter, reason="She runs on weekends without trouble (ep_4)."):
    return {"hypothesis_id": hid, "action": "retract", "reason": reason, "counter_evidence_ids": list(counter)}


# --------------------------------------------------------------------------- nothing to do

def test_no_llm_call_when_there_is_nothing_to_review(env):
    env.hyp("h_p", status="proposed", confidence=None)
    out = env.reflect()
    assert env.llm.calls == [] and out.prompt_version is None


def test_keep_changes_nothing(env):
    env.hyp("h_a")
    env.say("Skipped my run.")
    out = env.reflect({"hypothesis_id": "h_a", "action": "keep", "reason": "Still fits."})
    assert out.kept == ["h_a"] and env.revisions("h_a") == []
    assert "Statement h_a." in next(c for c in env.llm.calls if c.prompt_name == "reflect").user


# --------------------------------------------------------------------------- retract: beyond the user's say-so

def test_the_users_say_so_alone_never_retracts(env):
    """U-008 at reflection time: the raise turn and the reply after it don't count as counter-evidence."""
    env.hyp("h_a")
    env.say("Skipped my run.")                              # ep_1
    raised = env.say("Busy week.", surfaced=["h_a"])        # ep_2: Mirror raised it
    reply = env.say("No, that's not it at all.")            # ep_3: her reply
    env.mirror.record_response("p_ana", "h_a", UserReaction(
        kind=ReactionKind.REJECTED, user_words="No, that's not it at all.", conversation_id="c_1", at=clock.now()))
    out = env.reflect(retract("h_a", raised, reply, reason="She rejected it (ep_3)."))
    assert out.retracted == [] and out.ignored[0][0] == "h_a" and "say-so" in out.ignored[0][1]
    h = env.item("h_a")
    assert (h.status, h.confidence) == ("active", 2)        # the rejection already lowered it; still active


def test_counter_evidence_elsewhere_retracts_and_is_recorded(env):
    """U-022."""
    env.hyp("h_a")
    env.say("Skipped my run.")
    env.say("Busy week.", surfaced=["h_a"])
    env.say("No, that's not it.")
    counter = env.say("Ran 10k Saturday and Sunday, loved it. The weekday runs clash with my commute.",
                      conversation="c_2")
    out = env.reflect(retract("h_a", counter, "ep_3"))
    assert out.retracted == ["h_a"]
    h = env.item("h_a")
    assert h.status == "retracted" and h.confidence == 3 and counter in h.complicating_evidence
    assert "retracted in reflection" in h.basis and h.basis.startswith("Basis h_a (ep_1).")
    revs = env.revisions("h_a")
    assert {r["field"] for r in revs} == {"status", "basis", "complicating_evidence"}
    assert {(r["trigger_kind"], r["trigger_id"]) for r in revs} == {("reflection", out.run_id)}


def test_only_active_items_can_be_retracted_and_unknown_ids_are_ignored(env):
    env.hyp("h_r", status="retracted", confidence=1)
    env.hyp("h_p", status="proposed", confidence=None)
    ep = env.say("Ran today.")
    out = env.reflect(retract("h_r", ep), retract("h_p", ep), retract("h_nope", ep))
    assert out.retracted == [] and [i for i, _ in out.ignored] == ["h_r", "h_p", "h_nope"]


def test_one_decision_per_item(env):
    env.hyp("h_a")
    env.say("x")
    ep = env.say("Ran 10k.", conversation="c_2")
    out = env.reflect({"hypothesis_id": "h_a", "action": "keep", "reason": "fine"}, retract("h_a", ep))
    assert env.item("h_a").status == "active" and out.ignored == [("h_a", "a second decision for the same item")]


# --------------------------------------------------------------------------- reactivate

def test_reactivation_needs_evidence_after_the_retraction(env):
    """U-023."""
    before = env.say("Didn't feel like running.")
    clock.advance(hours=1)
    env.hyp("h_r", status="retracted", confidence=2, evidence=("ep_9",))
    clock.advance(hours=1)
    out = env.reflect({"hypothesis_id": "h_r", "action": "reactivate", "reason": "x", "new_evidence_ids": [before],
                       "confidence": 2})
    assert out.reactivated == {} and env.item("h_r").status == "retracted"

    after = env.say("Honestly I just don't feel like running anymore, even on weekends.")
    out = env.reflect({"hypothesis_id": "h_r", "action": "reactivate", "confidence": 5,
                       "reason": "She says it directly now.", "new_evidence_ids": [after]})
    h = env.item("h_r")
    assert out.reactivated == {"h_r": 2} and (h.status, h.confidence) == ("active", 2)
    assert after in h.supporting_evidence and "reactivated in reflection" in h.basis


# --------------------------------------------------------------------------- supersede

def test_supersede_with_a_sharper_replacement(env):
    env.hyp("h_a", confidence=2, sens=TENDER, private=1)
    env.say("Weekday runs never happen.")
    ep = env.say("The 7am slot is the problem, the commute eats it.", conversation="c_2")
    out = env.reflect({"hypothesis_id": "h_a", "action": "supersede", "reason": "It's about the morning slot.",
                       "new_evidence_ids": [ep],
                       "replacement": {"statement": "Weekday morning runs lose out to the commute.",
                                       "type": "pattern", "category": "routines", "confidence": 4}})
    new_id = out.superseded["h_a"]
    old, new = env.item("h_a"), env.item(new_id)
    assert (old.status, old.superseded_by) == ("superseded", new_id)
    assert (new.status, new.confidence, new.private) == ("active", 3, True)        # capped at MODERATE, not at 2
    assert new.sensitivity.types == ["self-image-touch"] and ep in new.supporting_evidence
    assert [r["field"] for r in env.revisions(new_id)] == ["created"]
    assert "confidence capped from 4 to 3" in env.revisions(new_id)[0]["note"]
    assert old.confidence == 2                                                      # the old item keeps its own
    state = ConversationState(participant_id="p_ana", conversation_id="c_3", current_message="hi", now=clock.now())
    assert [i.id for i in env.mirror.get_relevant_context(state).items] == [new_id]


def test_supersede_by_an_existing_item(env):
    env.hyp("h_a")
    env.hyp("h_b")
    env.say("x")
    out = env.reflect({"hypothesis_id": "h_a", "action": "supersede", "reason": "h_b says it better.",
                       "superseded_by_id": "h_b"},
                      {"hypothesis_id": "h_b", "action": "supersede", "reason": "loop", "superseded_by_id": "h_b"})
    assert out.superseded == {"h_a": "h_b"} and env.item("h_b").status == "active"


def test_supersede_needs_a_target(env):
    env.hyp("h_a")
    env.say("x")
    out = env.reflect({"hypothesis_id": "h_a", "action": "supersede", "reason": "vague"})
    assert env.item("h_a").status == "active" and out.ignored


# --------------------------------------------------------------------------- agenda tidy-up

def test_reflection_tidies_the_agenda(env):
    env.hyp("h_a")
    counter = env.say("Ran 10k, loved it.", conversation="c_2")
    c = env.conn()
    with c:
        follow = agenda.add_item(c, "Check on the running plan", "persistent", ["h_a"], clock.now(), review_every_days=3)
        old = agenda.add_item(c, "Ask how the race went", "time-bounded", [], clock.now(),
                              expires_at=clock.now() + timedelta(hours=1))
    c.close()
    clock.advance(hours=2)
    out = env.reflect(retract("h_a", counter))
    assert out.agenda_closed == [follow.id] and out.agenda_expired == [old.id]
