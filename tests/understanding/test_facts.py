"""D2 part 2: shared-context extraction. The LLM is faked; these test the code around it."""

import pytest

from src import clock
from src.contract import Episode, ResponseMode
from src.llm import FakeLLM
from src.understanding import episodic, facts, store
from src.understanding.service import Understanding


def episode(eid, turn, user_text, mode=ResponseMode.REFLECT, conversation="c_1"):
    return Episode(id=eid, participant_id="p_lin", conversation_id=conversation, turn_index=turn,
                   user_text=user_text, assistant_text="Mm.", response_mode=mode, at=clock.now())


def extract_calls(fake):
    """Only the fact-extraction calls (each turn also makes a hypothesis-generation call)."""
    return [c for c in fake.calls if c.prompt_name == "extract_facts"]


class Script:
    """A FakeLLM handler that returns the next scripted answer on each call."""
    def __init__(self, *answers):
        self.answers = list(answers)

    def __call__(self, variables):
        return {"facts": self.answers.pop(0)}


@pytest.fixture
def setup(tmp_path, frozen):
    store.create_participant("p_lin", "America/New_York", tmp_path)

    def make(*answers):
        fake = FakeLLM({"extract_facts": Script(*answers)})
        return Understanding(tmp_path, llm=fake), fake

    def read(fn, *args):
        conn = store.open_participant("p_lin", tmp_path)
        try:
            return fn(conn, *args)
        finally:
            conn.close()

    return make, read


def test_facts_are_stored_with_their_source_episode(setup):
    make, read = setup
    mirror, fake = make([{"subject": "advisor meeting", "fact": "Advisor meeting on Friday, December 4.", "private": False}])
    mirror.record_observation(episode("ep_1", 0, "My advisor meeting is on Friday."))
    [f] = read(facts.current_facts)
    assert (f.subject, f.fact, f.source_episode_id, f.private) == (
        "advisor meeting", "Advisor meeting on Friday, December 4.", "ep_1", False)
    assert f.mentioned_at == clock.now()


def test_the_prompt_gets_local_date_known_facts_and_both_texts(setup):
    make, read = setup
    mirror, fake = make([{"subject": "Mei (sister)", "fact": "Lives in Chicago.", "private": False}], [])
    mirror.record_observation(episode("ep_1", 0, "My sister Mei lives in Chicago."))
    clock.advance(minutes=1)
    mirror.record_observation(episode("ep_2", 1, "Anyway."))
    first, second = extract_calls(fake)
    assert "Tuesday, December 1, 2026, 04:00 (America/New_York)" in first.user   # 09:00 UTC = 04:00 EST
    assert "(none yet)" in first.user and "Mm." in first.user
    known = read(facts.current_facts)[0]
    assert f"{known.id} · Mei (sister) · Lives in Chicago." in second.user


def test_a_changed_fact_supersedes_the_old_one_which_stays(setup):
    make, read = setup
    mirror, fake = make([{"subject": "Mei (sister)", "fact": "Lives in Chicago.", "private": False}], None)
    mirror.record_observation(episode("ep_1", 0, "Mei lives in Chicago."))
    old = read(facts.current_facts)[0]
    fake.handlers["extract_facts"] = Script(
        [{"subject": "Mei (sister)", "fact": "Moved to Boston.", "private": False, "replaces_fact_id": old.id}])
    clock.advance(days=2)
    mirror.record_observation(episode("ep_2", 0, "Mei moved to Boston!", conversation="c_2"))

    [new] = read(facts.current_facts)
    assert new.fact == "Moved to Boston." and new.source_episode_id == "ep_2"
    history = read(facts.fact_history, new.id)
    assert [f.fact for f in history] == ["Moved to Boston.", "Lives in Chicago."]   # the old fact is kept


def test_a_bad_replaces_pointer_becomes_a_plain_new_fact(setup):
    make, read = setup
    mirror, _ = make([{"subject": "thesis", "fact": "Chapter 2 due Jan 15.", "private": False,
                       "replaces_fact_id": "f_does_not_exist"}])
    mirror.record_observation(episode("ep_1", 0, "Chapter 2 is due January 15."))
    assert [f.fact for f in read(facts.current_facts)] == ["Chapter 2 due Jan 15."]


def test_privacy_is_never_lost_when_a_fact_changes(setup):
    make, read = setup
    mirror, fake = make([{"subject": "Sam's father", "fact": "Has a heart condition.", "private": True}], None)
    mirror.record_observation(episode("ep_1", 0, "My dad has a heart condition."))
    old = read(facts.current_facts)[0]
    fake.handlers["extract_facts"] = Script(
        [{"subject": "Sam's father", "fact": "Is recovering well.", "private": False, "replaces_fact_id": old.id}])
    clock.advance(days=1)
    mirror.record_observation(episode("ep_2", 1, "He's recovering well."))
    [new] = read(facts.current_facts)
    assert new.private is True


def test_repeats_of_known_facts_are_not_stored_twice(setup):
    make, read = setup
    same = {"subject": "thesis", "fact": "Due in May.", "private": False}
    mirror, _ = make([same, dict(same, fact="due in  MAY.")], [same])
    mirror.record_observation(episode("ep_1", 0, "Thesis is due in May."))
    clock.advance(days=1)
    mirror.record_observation(episode("ep_2", 1, "Like I said, due in May."))
    assert len(read(facts.current_facts)) == 1


def test_safety_turns_are_never_sent_for_extraction(setup):
    make, read = setup
    mirror, fake = make()
    mirror.record_observation(episode("ep_1", 0, "(crisis message)", mode=ResponseMode.SAFETY))
    assert fake.calls == [] and read(facts.current_facts) == []   # no LLM call of any kind


def test_a_retried_episode_is_not_extracted_again(setup):
    make, read = setup
    mirror, fake = make([{"subject": "thesis", "fact": "Due in May.", "private": False}])
    ep = episode("ep_1", 0, "Thesis is due in May.")
    mirror.record_observation(ep)
    mirror.record_observation(ep)
    assert len(extract_calls(fake)) == 1


def test_an_llm_failure_keeps_the_episode_and_does_not_raise(setup, caplog):
    make, read = setup
    def boom(variables):
        raise RuntimeError("API down")
    mirror, fake = make()
    fake.handlers["extract_facts"] = boom
    mirror.record_observation(episode("ep_1", 0, "Thesis is due in May."))
    assert [e.id for e in read(episodic.list_episodes)] == ["ep_1"]
    assert read(facts.current_facts) == []
    assert "fact extraction failed for episode ep_1" in caplog.text
