"""D2 part 3: hypothesis generation. The LLM is faked; these test the checks around it."""

import json
from datetime import timedelta

import pytest

from src import clock, db
from src.contract import Episode, ResponseMode
from src.llm import FakeLLM, load_prompt
from src.understanding import facts, hypotheses, store
from src.understanding.hypotheses import RECENT_EPISODES
from src.understanding.service import Understanding


def episode(eid, turn, text, mode=ResponseMode.REFLECT):
    return Episode(id=eid, participant_id="p_lin", conversation_id="c_1", turn_index=turn,
                   user_text=text, assistant_text="Mm.", response_mode=mode, at=clock.now())


def proposal(statement="Starts tasks once they feel interesting.", support=("ep_1",), **kw):
    return {"statement": statement, "type": "pattern", "category": "study",
            "supporting_episode_ids": list(support), "rationale": "Seen when she talks about the thesis.", **kw}


@pytest.fixture
def env(tmp_path, frozen):
    store.create_participant("p_lin", "America/New_York", tmp_path)

    class Env:
        def __init__(self):
            self.answers = []
            self.fake = FakeLLM({"generate_hypotheses": lambda v: {"hypotheses": self.answers.pop(0) if self.answers else []}})
            self.mirror = Understanding(tmp_path, llm=self.fake)
            self.turn = 0

        def say(self, text, *answer, mode=ResponseMode.REFLECT):
            """Record one turn; `answer` is what the fake generator proposes for it."""
            self.answers.append(list(answer))
            self.turn += 1
            ep = episode(f"ep_{self.turn}", self.turn, text, mode)
            self.mirror.record_observation(ep)
            clock.advance(hours=6)
            return ep

        def read(self, fn, *args):
            conn = store.open_participant("p_lin", tmp_path)
            try:
                return fn(conn, *args)
            finally:
                conn.close()

        def gen_calls(self):
            return [c for c in self.fake.calls if c.prompt_name == "generate_hypotheses"]

        def add_retracted(self, hid, statement, evidence, at):
            conn = store.open_participant("p_lin", tmp_path)
            with conn:
                conn.execute(
                    "INSERT INTO hypothesis (id, created_at, last_revised_at, type, category, content, confidence,"
                    " basis, supporting_evidence, status) VALUES (?, ?, ?, 'tendency', 'health-habits', ?, 2, ?, ?, 'retracted')",
                    (hid, db.to_db_time(at), db.to_db_time(at), statement,
                     "Retracted: she said it's the commute, not motivation.", json.dumps(evidence)))
            conn.close()

    return Env()


# --------------------------------------------------------------------------- what gets stored

def test_a_new_hypothesis_is_proposed_with_no_confidence(env):
    sens = {"description": "She has called herself lazy about this.", "types": ["self-image-touch"]}
    env.say("I only get going on the thesis when a section gets interesting.",
            proposal(sensitivity=sens, complicating_episode_ids=["ep_1"]))
    [h] = env.read(hypotheses.list_hypotheses)
    assert (h.status, h.confidence, h.basis) == ("proposed", None, None)
    assert (h.type, h.category, h.supporting_evidence) == ("pattern", "study", ["ep_1"])
    assert h.complicating_evidence == []          # an id can't count for and against at once
    assert h.sensitivity.types == ["self-image-touch"] and h.sensitivity.trajectory.value == "unclear"
    assert h.created_at == clock.now() - timedelta(hours=6)


def test_why_it_was_proposed_goes_in_a_created_revision(env):
    env.say("thesis talk", proposal())
    [h] = env.read(hypotheses.list_hypotheses)
    [rev] = env.read(hypotheses.revisions, h.id)
    assert (rev["field"], rev["trigger_kind"], rev["trigger_id"]) == ("created", "episode", "ep_1")
    assert json.loads(rev["new"]) == {"status": "proposed"}
    version = load_prompt("generate_hypotheses").version
    assert rev["note"] == f"generate_hypotheses {version}: Seen when she talks about the thesis."


def test_evidence_must_be_episodes_that_were_shown(env):
    env.say("one", proposal("A", support=["ep_1", "ep_99"]), proposal("B", support=["ep_404"]))
    [h] = env.read(hypotheses.list_hypotheses)
    assert (h.statement, h.supporting_evidence) == ("A", ["ep_1"])


def test_a_copy_of_a_current_hypothesis_is_dropped(env):
    env.say("one", proposal("Starts tasks once they feel interesting."))
    env.say("two", proposal("starts tasks once they feel  interesting", support=["ep_2"]))
    assert len(env.read(hypotheses.list_hypotheses)) == 1


def test_at_most_two_new_hypotheses_per_turn(env):
    env.say("one", proposal("A"), proposal("B"), proposal("C"))
    assert [h.statement for h in env.read(hypotheses.list_hypotheses)] == ["A", "B"]


# --------------------------------------------------------------------------- the retracted check (decision 0015)

WRONG = "Is losing motivation for exercise."


def test_a_retracted_idea_without_new_evidence_is_not_formed_again(env):
    env.say("tired, skipped my run")                         # ep_1
    env.say("skipped again")                                 # ep_2
    env.add_retracted("h_old", WRONG, ["ep_1"], clock.now())
    env.say("still tired", proposal("Seems to be losing interest in running.", support=["ep_1", "ep_2"],
                                    resembles_retracted_id="h_old"))
    # ep_1 was already weighed; ep_2 is unweighed but came before the retraction: neither is new
    assert env.read(hypotheses.list_hypotheses, "proposed") == []


def test_a_retracted_idea_with_new_evidence_can_be_proposed_again(env):
    env.say("tired, skipped my run")                         # ep_1
    env.add_retracted("h_old", WRONG, ["ep_1"], clock.now())
    clock.advance(minutes=1)
    env.say("I don't even want to run anymore, the commute is fine now")   # ep_2, after the retraction
    env.say("same", proposal("Seems to be losing interest in running.", support=["ep_1", "ep_2"],
                             resembles_retracted_id="h_old"))
    [h] = env.read(hypotheses.list_hypotheses, "proposed")
    assert env.read(hypotheses.get_hypothesis, "h_old").status == "retracted"     # the old item is untouched
    note = env.read(hypotheses.revisions, h.id)[0]["note"]
    assert "Resembles retracted h_old; new evidence: ep_2." in note


def test_a_word_for_word_retracted_idea_is_caught_even_if_not_flagged(env):
    env.say("tired")                                         # ep_1
    env.add_retracted("h_old", WRONG, ["ep_1"], clock.now())
    env.say("tired again", proposal("is losing motivation for exercise", support=["ep_1"]))
    assert env.read(hypotheses.list_hypotheses, "proposed") == []


def test_the_prompt_sees_current_and_retracted_items(env):
    env.say("one", proposal("A"))
    env.add_retracted("h_old", WRONG, ["ep_1"], clock.now())
    env.say("two")
    v = env.gen_calls()[-1].variables
    assert "· pattern · study · A" in v["current_hypotheses"]
    assert "h_old · Is losing motivation for exercise." in v["retracted_hypotheses"]
    assert "evidence it had: ep_1" in v["retracted_hypotheses"]


# --------------------------------------------------------------------------- what the LLM sees

def test_safety_turns_are_never_used(env):
    env.say("ordinary turn")
    env.say("(crisis)", proposal("Should never be stored.", support=["ep_2"]), mode=ResponseMode.SAFETY)
    env.say("next turn")
    assert len(env.gen_calls()) == 2                         # nothing called for the safety turn
    shown = env.gen_calls()[-1].variables["recent_turns"]
    assert "ep_1" in shown and "ep_3" in shown and "(crisis)" not in shown and "ep_2" not in shown
    assert env.read(hypotheses.list_hypotheses) == []


def test_only_the_recent_window_is_shown(env):
    for i in range(RECENT_EPISODES + 3):
        env.say(f"turn {i}")
    shown = env.gen_calls()[-1].variables["recent_turns"]
    assert "- ep_4 ·" in shown and "- ep_3 ·" not in shown and f"- ep_{RECENT_EPISODES + 3} ·" in shown


def test_dates_are_shown_in_the_persons_time_zone(env):
    env.say("hello")
    assert "Tue Dec 1, 04:00" in env.gen_calls()[0].variables["recent_turns"]   # 09:00 UTC


# --------------------------------------------------------------------------- the pipeline

def test_one_failing_step_does_not_stop_the_other(env, caplog):
    def boom(v):
        raise RuntimeError("generation down")
    env.fake.handlers["generate_hypotheses"] = boom
    env.fake.handlers["extract_facts"] = lambda v: {"facts": [{"subject": "thesis", "fact": "Due in May.", "private": False}]}
    env.say("Thesis is due in May.")
    assert [f.fact for f in env.read(facts.current_facts)] == ["Due in May."]
    assert "hypothesis generation failed for episode ep_1" in caplog.text
