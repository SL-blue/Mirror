"""PR review fixes (Lan): overlapping runs can't overwrite each other, and supersede keeps the raise history.

Real concurrency is simulated deterministically: the fake LLM's handler does the "other" work while the run
under test is waiting for its LLM answer, exactly where a slow Claude call leaves the gap.
"""

import json
import sqlite3
import threading
import time

import pytest

from src import clock, db
from src.contract import ConversationState, Episode, ReactionKind, ResponseMode, UserReaction
from src.llm import FakeLLM
from src.understanding import episodic, evaluation, feedback, hypotheses, reflection, store
from src.understanding.service import Understanding

PID = "p_sam"


@pytest.fixture
def folder(tmp_path, frozen):
    store.create_participant(PID, "UTC", tmp_path)
    return tmp_path


def conn_for(folder):
    return store.open_participant(PID, folder)


def episode(i, text="x", surfaced=(), conversation="c_1"):
    e = Episode(id=f"ep_{i}", participant_id=PID, conversation_id=conversation, turn_index=i, user_text=text,
                assistant_text="ok", response_mode=ResponseMode.REFLECT, surfaced_item_ids=list(surfaced),
                at=clock.now())
    clock.advance(minutes=1)
    return e


def add_item(folder, hid, status="active", confidence=2):
    c = conn_for(folder)
    now = db.to_db_time(clock.now())
    with c:
        c.execute("INSERT INTO hypothesis (id, created_at, last_revised_at, type, category, content, confidence,"
                  " basis, supporting_evidence, status) VALUES (?, ?, ?, 'pattern', 'routines', ?, ?, ?, '[\"ep_1\"]', ?)",
                  (hid, now, now, f"Statement {hid}.", None if status == "proposed" else confidence,
                   None if status == "proposed" else "Basis (ep_1).", status))
    c.close()


def reject(c, hid, words="that's not it", conversation="c_1"):
    feedback.record_response(c, hid, UserReaction(kind=ReactionKind.REJECTED, user_words=words,
                                                  conversation_id=conversation, at=clock.now()))


def get(folder, hid):
    c = conn_for(folder)
    try:
        return hypotheses.get_hypothesis(c, hid)
    finally:
        c.close()


# --------------------------------------------------------------------------- 1. stale runs don't overwrite

def test_a_stale_evaluation_run_leaves_an_item_another_run_already_evaluated(folder):
    add_item(folder, "h_a", status="proposed")
    c = conn_for(folder)
    episodic.save_episode(c, episode(1))

    def meanwhile(v):
        # while run A waits for Claude: run B activates the item, Mirror raises it, the user rejects it
        other = conn_for(folder)
        evaluation.evaluate_proposed(other, FakeLLM({"evaluate_hypotheses": lambda _: {"evaluations": [
            {"hypothesis_id": "h_a", "decision": "activate", "confidence": 3, "basis": "B (ep_1)."}]}}))
        episodic.save_episode(other, episode(2, surfaced=["h_a"]))
        reject(other, "h_a")
        other.close()
        return {"evaluations": [{"hypothesis_id": "h_a", "decision": "activate", "confidence": 3,
                                 "basis": "A, from a stale view (ep_1)."}]}

    out = evaluation.evaluate_proposed(c, FakeLLM({"evaluate_hypotheses": meanwhile}))
    c.close()
    h = get(folder, "h_a")
    assert (h.status, h.confidence) == ("active", 2)                    # the rejection's 3 -> 2 survives
    assert '"that\'s not it"' in h.basis and "stale" not in h.basis
    assert out.activated == {} and "another run evaluated it" in out.ignored[0][1]


def test_reflection_skips_an_item_that_changed_while_it_waited(folder):
    add_item(folder, "h_a", confidence=3)
    c = conn_for(folder)
    episodic.save_episode(c, episode(1, surfaced=["h_a"]))
    episodic.save_episode(c, episode(2, "Ran 10k on Sunday.", conversation="c_2"))

    def meanwhile(v):
        other = conn_for(folder)
        reject(other, "h_a", "nope, wrong")                             # a reaction lands mid-reflection
        other.close()
        return {"decisions": [{"hypothesis_id": "h_a", "action": "retract", "reason": "Ran fine (ep_2).",
                               "counter_evidence_ids": ["ep_2"]}]}

    out = reflection.reflect(c, FakeLLM({"reflect": meanwhile}))
    c.close()
    h = get(folder, "h_a")
    assert (h.status, h.confidence) == ("active", 2) and '"nope, wrong"' in h.basis
    assert out.retracted == [] and "changed while reflection waited" in out.ignored[0][1]


def test_record_response_holds_the_write_lock_from_read_to_write(folder, monkeypatch):
    add_item(folder, "h_a")
    c = conn_for(folder)
    episodic.save_episode(c, episode(1, surfaced=["h_a"]))
    seen = {}
    real = feedback._basis_line

    def probe(*args):
        other = sqlite3.connect(store.participant_path(PID, folder), timeout=0.05)
        try:
            other.execute("BEGIN IMMEDIATE")                             # another writer tries to get in
        except sqlite3.OperationalError as e:
            seen["blocked"] = str(e)
        finally:
            other.close()
        return real(*args)

    monkeypatch.setattr(feedback, "_basis_line", probe)
    reject(c, "h_a")
    c.close()
    assert "locked" in seen["blocked"] and get(folder, "h_a").confidence == 1


def test_write_transaction_refuses_to_nest_and_rolls_back_on_error(folder):
    c = conn_for(folder)
    with pytest.raises(ValueError):
        with db.write_transaction(c):
            c.execute("UPDATE participant SET study_arm = 'x'")
            raise ValueError("boom")
    assert c.execute("SELECT study_arm FROM participant").fetchone()[0] is None
    with db.write_transaction(c):
        with pytest.raises(RuntimeError):
            with db.write_transaction(c):
                pass
    c.close()


# --------------------------------------------------------------------------- 1b. the per-participant lock

def test_analysis_runs_one_at_a_time_but_turns_are_saved_at_once(folder):
    state = {"running": 0, "max": 0, "second_saved_while_first_ran": False}

    def slow_facts(v):
        state["running"] += 1
        state["max"] = max(state["max"], state["running"])
        if "first" in v["user_text"]:
            for _ in range(100):                                         # up to 2 s for turn 2 to be stored
                c = conn_for(folder)
                n = c.execute("SELECT count(*) FROM episode").fetchone()[0]
                c.close()
                if n == 2:
                    state["second_saved_while_first_ran"] = True
                    break
                time.sleep(0.02)
        state["running"] -= 1
        return {"facts": []}

    mirror = Understanding(folder, llm=FakeLLM({"extract_facts": slow_facts}))
    e1, e2 = episode(1, "first message"), episode(2, "second message")
    t1 = threading.Thread(target=mirror.record_observation, args=(e1,))
    t1.start()
    time.sleep(0.05)
    t2 = threading.Thread(target=mirror.record_observation, args=(e2,))
    t2.start()
    t1.join(5)
    t2.join(5)
    assert state["max"] == 1 and state["second_saved_while_first_ran"]


def test_delete_waits_for_a_running_analysis(folder):
    release = threading.Event()
    mirror = Understanding(folder, llm=FakeLLM({"extract_facts": lambda v: release.wait(5) and {"facts": []}}))
    t1 = threading.Thread(target=mirror.record_observation, args=(episode(1),))
    t1.start()
    time.sleep(0.05)
    t2 = threading.Thread(target=mirror.delete_participant, args=(PID,))
    t2.start()
    time.sleep(0.1)
    assert t2.is_alive() and store.participant_path(PID, folder).exists()   # waiting, not deleting mid-run
    release.set()
    t1.join(5)
    t2.join(5)
    assert not store.participant_path(PID, folder).exists()


def test_reaction_is_not_blocked_by_a_running_analysis(folder):
    add_item(folder, "h_a")
    release = threading.Event()
    mirror = Understanding(folder, llm=FakeLLM({"extract_facts": lambda v: release.wait(5) and {"facts": []}}))
    t = threading.Thread(target=mirror.record_observation, args=(episode(1, surfaced=["h_a"]),))
    t.start()
    time.sleep(0.05)
    started = time.monotonic()
    mirror.record_response(PID, "h_a", UserReaction(kind=ReactionKind.REJECTED, user_words="no",
                                                    conversation_id="c_1", at=clock.now()))
    assert time.monotonic() - started < 1 and get(folder, "h_a").confidence == 1
    release.set()
    t.join(5)


# --------------------------------------------------------------------------- 2. supersede keeps raise history

def supersede(folder, hid, new_statement):
    c = conn_for(folder)
    try:
        out = reflection.reflect(c, FakeLLM({"reflect": lambda v: {"decisions": [
            {"hypothesis_id": hid, "action": "supersede", "reason": "sharper (ep_1)",
             "replacement": {"statement": new_statement, "type": "pattern", "category": "routines",
                             "confidence": 3}}]}}))
    finally:
        c.close()
    return out.superseded[hid]


def test_a_replacement_carries_the_raises_and_reactions_of_what_it_replaced(folder):
    add_item(folder, "h_a")
    c = conn_for(folder)
    episodic.save_episode(c, episode(1, surfaced=["h_a"]))
    reject(c, "h_a", "nope")
    c.close()
    first = supersede(folder, "h_a", "Sharper.")
    c = conn_for(folder)
    episodic.save_episode(c, episode(2, surfaced=[first], conversation="c_2"))
    c.close()
    second = supersede(folder, first, "Sharper still.")                 # a chain of two

    mirror = Understanding(folder, llm=FakeLLM())
    ctx = mirror.get_relevant_context(ConversationState(participant_id=PID, conversation_id="c_9",
                                                        current_message="hi", now=clock.now()))
    [item] = [i for i in ctx.items if i.kind == "hypothesis"]
    assert item.id == second
    assert [(r.conversation_id, r.reaction, r.user_words) for r in item.times_raised] == [
        ("c_1", ReactionKind.REJECTED, "nope"), ("c_2", None, None)]       # HR-3 sees the rejection
    c = conn_for(folder)
    assert hypotheses.lineage(c, second) == [second, first, "h_a"]
    c.close()


def test_say_so_on_the_old_wording_cant_retract_the_replacement(folder):
    add_item(folder, "h_a")
    c = conn_for(folder)
    episodic.save_episode(c, episode(1, surfaced=["h_a"]))
    episodic.save_episode(c, episode(2, "No, that's not it."))           # his reply to the raise
    c.close()
    new = supersede(folder, "h_a", "Sharper.")
    c = conn_for(folder)
    out = reflection.reflect(c, FakeLLM({"reflect": lambda v: {"decisions": [
        {"hypothesis_id": new, "action": "retract", "reason": "He said no (ep_2).", "counter_evidence_ids": ["ep_2"]}]}}))
    shown = json.dumps(out.ignored)
    c.close()
    assert get(folder, new).status == "active" and "say-so" in shown
