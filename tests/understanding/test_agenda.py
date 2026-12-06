"""D4: the agenda. Planning (fake LLM), due items on the simulated clock, mark_done, agenda_ids."""

import re
import sqlite3
from datetime import timedelta

import pytest

from src import clock, db
from src.contract import Confidence, ConversationState, Episode, LifecycleMode, ResponseMode
from src.llm import FakeLLM
from src.understanding import agenda, store
from src.understanding.service import Understanding

MEETING = {"subject": "advisor meeting", "fact": "On Friday, December 4.", "private": False}


@pytest.fixture
def env(tmp_path, frozen):
    store.create_participant("p_lin", "America/New_York", tmp_path)

    class Env:
        turn = 0
        plan: list = []                       # what the fake plan_agenda returns next
        facts_to_extract: list = [MEETING]

        def __init__(self):
            self.llm = FakeLLM({"extract_facts": lambda v: {"facts": self.facts_to_extract},
                                "plan_agenda": self._plan})
            self.mirror = Understanding(tmp_path, llm=self.llm)

        def _plan(self, v):
            ids = re.findall(r"\b(f_\w+|h_\w+)\b", v["facts"] + v["hypotheses"])
            return {"items": [dict(i, linked_item_ids=i.get("linked_item_ids") or ids[:1]) for i in self.plan]}

        def say(self, text="Advisor meeting on Friday.", mode=ResponseMode.REFLECT):
            self.turn += 1
            self.mirror.record_observation(Episode(
                id=f"ep_{self.turn}", participant_id="p_lin", conversation_id="c_1", turn_index=self.turn,
                user_text=text, assistant_text="ok", response_mode=mode, at=clock.now()))
            return f"ep_{self.turn}"

        def conn(self):
            return store.open_participant("p_lin", tmp_path)

        def items(self, *statuses):
            c = self.conn()
            try:
                return agenda.list_items(c, *statuses)
            finally:
                c.close()

        def status(self, agenda_id):
            c = self.conn()
            try:
                return agenda.status_of(c, agenda_id)
            finally:
                c.close()

        def due(self, at=None):
            return self.mirror.get_due_agenda("p_lin", at or clock.now())

    return Env()


def iso(dt):
    return dt.isoformat()


def ask_about_meeting(due_in=timedelta(days=3), expires_in=timedelta(days=6)):
    now = clock.now()
    return {"description": "Ask how the advisor meeting went", "lifecycle_mode": "time-bounded",
            "due_at": iso(now + due_in), "expires_at": iso(now + expires_in), "rationale": "She was worried."}


# --------------------------------------------------------------------------- planning

def test_a_new_fact_leads_to_a_time_bounded_item_linked_to_it(env):
    """U-005, code half: the meeting fact and a time-bounded follow-up."""
    env.plan = [ask_about_meeting()]
    env.say()
    [item] = env.items("open")
    assert item.lifecycle_mode == LifecycleMode.TIME_BOUNDED and item.description == "Ask how the advisor meeting went"
    assert item.linked_item_ids[0].startswith("f_")
    assert item.due_at == clock.now() + timedelta(days=3) and item.review_at is None


def test_planning_runs_only_when_the_turn_added_something(env):
    env.facts_to_extract = []
    env.say("hi")
    assert "plan_agenda" not in [c.prompt_name for c in env.llm.calls]
    env.facts_to_extract = [MEETING]
    env.say()
    assert [c.prompt_name for c in env.llm.calls].count("plan_agenda") == 1


def test_safety_turns_plan_nothing(env):
    env.plan = [ask_about_meeting()]
    env.say("(crisis)", mode=ResponseMode.SAFETY)
    assert env.llm.calls == [] and env.items() == []


def test_a_persistent_item_is_first_reviewed_one_period_later(env):
    env.plan = [{"description": "Check how the thesis writing is going", "lifecycle_mode": "persistent",
                 "review_every_days": 3}]
    env.say()
    [item] = env.items()
    assert item.review_at == clock.now() + timedelta(days=3) and item.expires_at is None


@pytest.mark.parametrize("bad, reason", [
    (dict(expires_at=None), "expires_at"),
    (dict(expires_at="2026-11-30T09:00:00+00:00", due_at=None), "already past"),
    (dict(due_at="2026-12-10T09:00:00+00:00", expires_at="2026-12-05T09:00:00+00:00"), "not before"),
    (dict(expires_at="2026-12-09T09:00:00"), "UTC offset"),
    (dict(linked_item_ids=["f_nope", "h_nope"]), "no current fact"),
    (dict(description="  "), "empty"),
])
def test_bad_plans_are_skipped(env, bad, reason):
    env.plan = [dict(ask_about_meeting(), **bad)]
    env.say()
    assert env.items() == []


def test_duplicates_and_more_than_two_are_skipped(env):
    env.plan = [ask_about_meeting(), ask_about_meeting()]
    env.say()
    assert len(env.items()) == 1
    env.facts_to_extract = [{"subject": "exam", "fact": "Stats exam on Thursday.", "private": False}]
    env.plan = [ask_about_meeting()] + [dict(ask_about_meeting(), description=f"Ask about thing {i}") for i in range(3)]
    env.say("Stats exam on Thursday.")
    assert [a.description for a in env.items()] == ["Ask how the advisor meeting went", "Ask about thing 0",
                                                    "Ask about thing 1"]


def test_a_due_time_already_past_means_due_now(env):
    env.plan = [ask_about_meeting(due_in=timedelta(days=-1))]
    env.say()
    [item] = env.items()
    assert item.due_at is None and env.due() == [item]


# --------------------------------------------------------------------------- get_due_agenda on the clock

def test_time_bounded_items_are_due_between_due_at_and_expires_at(env):
    env.plan = [ask_about_meeting()]
    env.say()
    [item] = env.items()
    assert env.due() == []                                     # Tuesday: too early
    clock.advance(days=3)
    assert [a.id for a in env.due()] == [item.id]              # Friday evening: due
    clock.advance(days=3)
    assert env.due() == []                                     # a week later: the moment passed
    assert env.status(item.id) == "expired"


def test_persistent_items_come_back_every_period(env):
    env.plan = [{"description": "Check how the thesis writing is going", "lifecycle_mode": "persistent",
                 "review_every_days": 2}]
    env.say()
    [item] = env.items()
    clock.advance(days=1)
    assert env.due() == []
    clock.advance(days=1)
    assert [a.id for a in env.due()] == [item.id]
    done = env.mirror.mark_agenda_done("p_lin", item.id)
    assert done.review_at == clock.now() + timedelta(days=2) and env.status(item.id) == "open"
    assert env.due() == []
    clock.advance(days=30)
    assert [a.id for a in env.due()] == [item.id]              # persistent items never expire


def test_mark_done_closes_a_time_bounded_item(env):
    env.plan = [ask_about_meeting()]
    env.say()
    [item] = env.items()
    clock.advance(days=3)
    env.mirror.mark_agenda_done("p_lin", item.id)
    assert env.status(item.id) == "done" and env.due() == []
    with pytest.raises(ValueError):
        env.mirror.mark_agenda_done("p_lin", item.id)
    with pytest.raises(agenda.UnknownAgendaItem):
        env.mirror.mark_agenda_done("p_lin", "ag_nope")


def test_due_items_are_ordered_earliest_first_and_now_must_be_aware(env):
    env.facts_to_extract = [MEETING, {"subject": "exam", "fact": "Stats exam Thursday.", "private": False}]
    env.plan = [dict(ask_about_meeting(due_in=timedelta(days=2)), description="Later one"),
                dict(ask_about_meeting(due_in=timedelta(days=1)), description="Earlier one")]
    env.say()
    clock.advance(days=2)
    assert [a.description for a in env.due()] == ["Earlier one", "Later one"]
    with pytest.raises(ValueError):
        env.mirror.get_due_agenda("p_lin", clock.now().replace(tzinfo=None))


# --------------------------------------------------------------------------- agenda_ids in retrieval

def test_hypothesis_items_carry_their_open_agenda_ids(env):
    c = env.conn()
    now = db.to_db_time(clock.now())
    with c:
        c.execute("INSERT INTO hypothesis (id, created_at, last_revised_at, type, category, content, confidence,"
                  " basis, supporting_evidence, status) VALUES ('h_a', ?, ?, 'pattern', 'study', 'x', 2, 'b (ep_1)',"
                  " '[]', 'active')", (now, now))
        item = agenda.add_item(c, "Check how the writing is going", "persistent", ["h_a"], clock.now(),
                               review_every_days=7)
    c.close()
    state = ConversationState(participant_id="p_lin", conversation_id="c_2", current_message="hi", now=clock.now())
    [h] = env.mirror.get_relevant_context(state, Confidence.SPECULATIVE).items
    assert h.agenda_ids == [item.id]


def test_review_period_is_for_persistent_items_only(env):
    c = env.conn()
    with pytest.raises(sqlite3.IntegrityError):
        with c:
            c.execute("INSERT INTO agenda_item (id, description, lifecycle_mode, expires_at, created_at,"
                      " review_every_days) VALUES ('ag_x', 'x', 'time-bounded', ?, ?, 3)",
                      (db.to_db_time(clock.now()), db.to_db_time(clock.now())))
    c.close()
