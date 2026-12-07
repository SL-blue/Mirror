"""D3 part 1: the evaluation step (decision 0015). The LLM is faked; these test the rules around it."""

import json
from datetime import timedelta

import pytest

from src import clock, db
from src.contract import Episode, ResponseMode
from src.llm import FakeLLM
from src.understanding import episodic, evaluation, hypotheses, store
from src.understanding.service import Understanding


@pytest.fixture
def conn(tmp_path, frozen):
    store.create_participant("p_lin", "America/New_York", tmp_path)
    c = store.open_participant("p_lin", tmp_path)
    for i in range(1, 4):
        episodic.save_episode(c, Episode(id=f"ep_{i}", participant_id="p_lin", conversation_id="c_1", turn_index=i,
                                         user_text=f"turn {i} text", assistant_text="Mm.",
                                         response_mode=ResponseMode.REFLECT, at=clock.now()))
        clock.advance(hours=1)
    yield c
    c.close()


def add(conn, hid, status="proposed", confidence=None, basis=None, support=("ep_1", "ep_2"), statement=None):
    now = db.to_db_time(clock.now())
    with conn:
        conn.execute("INSERT INTO hypothesis (id, created_at, last_revised_at, type, category, content, confidence,"
                     " basis, supporting_evidence, status) VALUES (?, ?, ?, 'pattern', 'study', ?, ?, ?, ?, ?)",
                     (hid, now, now, statement or f"Statement {hid}.", confidence, basis, json.dumps(list(support)), status))
        conn.execute("INSERT INTO revision (id, item_id, at, field, new, trigger_kind, trigger_id, note)"
                     " VALUES (?, ?, ?, 'created', '{\"status\": \"proposed\"}', 'episode', 'ep_2', ?)",
                     (f"rev_c_{hid}", hid, now, f"generate_hypotheses v0.1: rationale for {hid}."))


def fake(*evaluations):
    return FakeLLM({"evaluate_hypotheses": lambda v: {"evaluations": list(evaluations)}})


def ev(hid, decision="activate", confidence=2, basis="Seen twice (ep_1, ep_2); could be one bad week.", **kw):
    return {"hypothesis_id": hid, "decision": decision, "confidence": confidence, "basis": basis, **kw}


def changes(conn, hid):
    return {r["field"]: (r["old"], r["new"], r["trigger_kind"], r["note"])
            for r in hypotheses.revisions(conn, hid) if r["field"] != "created"}


# --------------------------------------------------------------------------- the two outcomes

def test_activate_sets_status_confidence_and_basis_with_a_revision_per_field(conn):
    add(conn, "h_1")
    out = evaluation.evaluate_proposed(conn, fake(ev("h_1")), trigger="ep_3")
    h = hypotheses.get_hypothesis(conn, "h_1")
    assert (h.status, h.confidence, h.basis) == ("active", 2, "Seen twice (ep_1, ep_2); could be one bad week.")
    assert h.last_revised_at == clock.now() and out.activated == {"h_1": 2}
    rows = changes(conn, "h_1")
    assert set(rows) == {"status", "confidence", "basis"}            # complicating didn't change: no row
    assert rows["status"][:3] == ('"proposed"', '"active"', "evaluation")
    assert rows["confidence"][:2] == (None, "2")
    assert rows["status"][3] == "evaluate_hypotheses v0.2, after ep_3"


def test_retract_a_proposed_item_with_a_basis_and_no_confidence(conn):
    add(conn, "h_1")
    out = evaluation.evaluate_proposed(conn, fake(ev("h_1", "retract", None, "Reads too much into one remark (ep_1).")))
    h = hypotheses.get_hypothesis(conn, "h_1")
    assert (h.status, h.confidence, h.basis) == ("retracted", None, "Reads too much into one remark (ep_1).")
    assert out.retracted == ["h_1"] and set(changes(conn, "h_1")) == {"status", "basis"}


def test_a_retracted_item_feeds_the_generators_retracted_check(conn):
    add(conn, "h_1", statement="Avoids mornings.")
    evaluation.evaluate_proposed(conn, fake(ev("h_1", "retract", None, "No support (ep_1).")))
    assert [h.statement for h in hypotheses.list_hypotheses(conn, "retracted")] == ["Avoids mornings."]


# --------------------------------------------------------------------------- the guards

@pytest.mark.parametrize("asked, stored", [(1, 1), (3, 3), (4, 3), (5, 3)])
def test_a_never_raised_item_is_capped_at_moderate(conn, asked, stored):
    add(conn, "h_1")
    out = evaluation.evaluate_proposed(conn, fake(ev("h_1", confidence=asked)))
    assert hypotheses.get_hypothesis(conn, "h_1").confidence == stored
    if asked > stored:
        assert out.capped == {"h_1": (asked, stored)}
        assert "capped from" in changes(conn, "h_1")["confidence"][3]
    else:
        assert out.capped == {}


def test_active_items_are_never_touched(conn):
    """active -> retracted is reflection's job alone (decision 0015)."""
    add(conn, "h_live", status="active", confidence=3, basis="Seen across contexts (ep_1, ep_2).")
    add(conn, "h_new")
    out = evaluation.evaluate_proposed(conn, fake(ev("h_live", "retract", None, "Wrong."), ev("h_new")))
    live = hypotheses.get_hypothesis(conn, "h_live")
    assert (live.status, live.confidence) == ("active", 3) and changes(conn, "h_live") == {}
    assert out.ignored[0][0] == "h_live" and "reflection" in out.ignored[0][1]
    assert out.activated == {"h_new": 2}


def test_no_llm_call_when_nothing_is_proposed(conn):
    add(conn, "h_live", status="active", confidence=3, basis="(ep_1)")
    llm = fake()
    assert evaluation.evaluate_proposed(conn, llm) == evaluation.EvaluationOutcome()
    assert llm.calls == []


def test_a_basis_that_cites_nothing_gets_the_evidence_appended(conn):
    add(conn, "h_1")
    add(conn, "h_2")
    evaluation.evaluate_proposed(conn, fake(ev("h_1", basis="Happens a lot."),
                                            ev("h_2", basis="Seen in ep_2 only.")))
    assert hypotheses.get_hypothesis(conn, "h_1").basis == "Happens a lot. (Evidence: ep_1, ep_2.)"
    assert hypotheses.get_hypothesis(conn, "h_2").basis == "Seen in ep_2 only."


@pytest.mark.parametrize("bad", [ev("h_1", confidence=None), ev("h_1", basis="   ")])
def test_an_incomplete_decision_leaves_the_item_proposed(conn, bad):
    add(conn, "h_1")
    out = evaluation.evaluate_proposed(conn, fake(bad))
    assert hypotheses.get_hypothesis(conn, "h_1").status == "proposed"
    assert out.still_proposed == ["h_1"] and len(out.ignored) == 1


def test_an_item_left_out_stays_proposed_and_is_evaluated_next_time(conn):
    add(conn, "h_1")
    add(conn, "h_2")
    out = evaluation.evaluate_proposed(conn, fake(ev("h_1")))
    assert out.still_proposed == ["h_2"]
    llm = fake(ev("h_2", confidence=1))
    evaluation.evaluate_proposed(conn, llm)
    assert "h_2 ·" in llm.calls[0].variables["proposed_hypotheses"]
    assert "h_1 ·" not in llm.calls[0].variables["proposed_hypotheses"]
    assert hypotheses.get_hypothesis(conn, "h_2").status == "active"


def test_counter_evidence_is_checked_and_recorded(conn):
    add(conn, "h_1")
    evaluation.evaluate_proposed(conn, fake(ev("h_1", complicating_episode_ids=["ep_3", "ep_1", "ep_99"])))
    h = hypotheses.get_hypothesis(conn, "h_1")
    assert h.complicating_evidence == ["ep_3"]          # ep_1 supports it; ep_99 doesn't exist
    assert changes(conn, "h_1")["complicating_evidence"][:2] == ("[]", '["ep_3"]')


def test_a_second_decision_for_the_same_item_is_ignored(conn):
    add(conn, "h_1")
    out = evaluation.evaluate_proposed(conn, fake(ev("h_1", confidence=1), ev("h_1", "retract", None, "x (ep_1)")))
    assert hypotheses.get_hypothesis(conn, "h_1").confidence == 1 and len(out.ignored) == 1


# --------------------------------------------------------------------------- what the LLM sees

def test_the_prompt_shows_cited_episodes_rationale_and_no_safety_turns(conn):
    episodic.save_episode(conn, Episode(id="ep_s", participant_id="p_lin", conversation_id="c_2", turn_index=0,
                                        user_text="(crisis)", assistant_text="(safety)",
                                        response_mode=ResponseMode.SAFETY, at=clock.now()))
    add(conn, "h_1", support=["ep_1"])
    llm = fake(ev("h_1", confidence=1))
    evaluation.evaluate_proposed(conn, llm)
    v = llm.calls[0].variables
    assert "cites: ep_1" in v["proposed_hypotheses"] and "rationale for h_1." in v["proposed_hypotheses"]
    assert "- ep_1 ·" in v["turns"] and "(crisis)" not in v["turns"]


def test_cited_episodes_outside_the_recent_window_are_still_shown(conn):
    for i in range(evaluation.RECENT_EPISODES + 2):
        clock.advance(hours=1)
        episodic.save_episode(conn, Episode(id=f"ep_x{i}", participant_id="p_lin", conversation_id="c_9", turn_index=i,
                                            user_text="later", assistant_text="Mm.",
                                            response_mode=ResponseMode.REFLECT, at=clock.now()))
    add(conn, "h_1", support=["ep_1"])
    llm = fake()
    evaluation.evaluate_proposed(conn, llm)
    turns = llm.calls[0].variables["turns"]
    assert "- ep_1 ·" in turns and "- ep_2 ·" not in turns


# --------------------------------------------------------------------------- in the pipeline

def test_record_observation_evaluates_what_it_just_proposed(tmp_path, frozen):
    store.create_participant("p_lin", "UTC", tmp_path)
    proposal = {"statement": "Works best late in the day.", "type": "tendency", "category": "routines",
                "supporting_episode_ids": ["ep_1"], "rationale": "Said evenings are her best time."}
    seen = []

    def evaluate(v):
        seen.append(v["proposed_hypotheses"])
        hid = v["proposed_hypotheses"].split(" · ")[0][2:]
        return {"evaluations": [ev(hid, confidence=1, basis="One remark (ep_1).")]}

    llm = FakeLLM({"generate_hypotheses": lambda v: {"hypotheses": [proposal]}, "evaluate_hypotheses": evaluate})
    mirror = Understanding(tmp_path, llm=llm)
    mirror.record_observation(Episode(id="ep_1", participant_id="p_lin", conversation_id="c_1", turn_index=0,
                                      user_text="I do my best work after 6pm.", assistant_text="Noted.",
                                      response_mode=ResponseMode.REFLECT, at=clock.now()))
    c = store.open_participant("p_lin", tmp_path)
    [h] = hypotheses.list_hypotheses(c)
    c.close()
    assert (h.status, h.confidence) == ("active", 1)
    assert [c.prompt_name for c in llm.calls] == ["extract_facts", "generate_hypotheses", "evaluate_hypotheses",
                                              "plan_agenda"]       # something was activated, so the agenda is planned


def test_a_safety_turn_runs_no_step_at_all(tmp_path, frozen):
    store.create_participant("p_lin", "UTC", tmp_path)
    llm = FakeLLM()
    Understanding(tmp_path, llm=llm).record_observation(
        Episode(id="ep_1", participant_id="p_lin", conversation_id="c_1", turn_index=0, user_text="(crisis)",
                assistant_text="(safety)", response_mode=ResponseMode.SAFETY, at=clock.now()))
    assert llm.calls == []


def test_a_turn_with_no_user_message_is_stored_but_not_mined(tmp_path, frozen):
    """A check-in opener (B sends user_text="" with initiated_by="mirror"): saved, but no LLM step runs."""
    store.create_participant("p_lin", "UTC", tmp_path)
    llm = FakeLLM()
    Understanding(tmp_path, llm=llm).record_observation(
        Episode(id="ep_1", participant_id="p_lin", conversation_id="c_1", turn_index=0, user_text="  ",
                assistant_text="Morning! How did the reading block go yesterday?",
                response_mode=ResponseMode.CHECK_IN, initiated_by="mirror", at=clock.now()))
    assert llm.calls == []
    c = store.open_participant("p_lin", tmp_path)
    assert c.execute("SELECT count(*) FROM episode WHERE id = 'ep_1'").fetchone()[0] == 1
    c.close()


def test_revisions_read_back_in_the_order_they_happened(conn):
    """Generation and evaluation can share one clock instant; ties must keep insertion order."""
    for i in range(5):
        add(conn, f"h_{i}")
    evaluation.evaluate_proposed(conn, fake(*[ev(f"h_{i}") for i in range(5)]))
    for i in range(5):
        assert [r["field"] for r in hypotheses.revisions(conn, f"h_{i}")] == ["created", "status", "confidence", "basis"]
