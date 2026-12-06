"""D2 part 1: the episodic log via record_observation."""

import sqlite3
from datetime import timedelta

import pytest

from src import clock
from src.contract import Episode, ResponseMode
from src.llm import FakeLLM
from src.understanding import episodic, store
from src.understanding.service import Understanding
from tests.conftest import T0


def make_episode(eid="ep_1", turn=0, conversation="c_1", participant="p_lin", at=None, **kw) -> Episode:
    fields = dict(id=eid, participant_id=participant, conversation_id=conversation, turn_index=turn,
                  user_text="I keep putting off the lit review.", assistant_text="What makes it hard to start?",
                  response_mode=ResponseMode.ASK, at=at or clock.now())
    fields.update(kw)
    return Episode(**fields)


@pytest.fixture
def mirror(tmp_path, frozen):
    store.create_participant("p_lin", "America/New_York", tmp_path)
    return Understanding(tmp_path, llm=FakeLLM())


def stored(tmp_path, participant="p_lin"):
    conn = store.open_participant(participant, tmp_path)
    try:
        return episodic.list_episodes(conn)
    finally:
        conn.close()


# --------------------------------------------------------------------------- participants

def test_create_participant_makes_one_file_with_one_row(tmp_path, frozen):
    path = store.create_participant("p_lin", "America/New_York", tmp_path)
    assert path == tmp_path / "p_lin.sqlite" and path.exists()
    conn = store.open_participant("p_lin", tmp_path)
    row = conn.execute("SELECT * FROM participant").fetchone()
    conn.close()
    assert (row["id"], row["timezone"], row["created_at"]) == ("p_lin", "America/New_York", T0.isoformat(timespec="microseconds"))


def test_create_participant_refuses_bad_input(tmp_path, frozen):
    with pytest.raises(ValueError):
        store.create_participant("p_lin", "Mars/Olympus_Mons", tmp_path)
    with pytest.raises(ValueError):
        store.create_participant("../etc", "UTC", tmp_path)      # ids must be safe as file names
    store.create_participant("p_lin", "UTC", tmp_path)
    with pytest.raises(FileExistsError):
        store.create_participant("p_lin", "UTC", tmp_path)


def test_unknown_participant_is_never_created_by_accident(tmp_path, frozen):
    with pytest.raises(store.UnknownParticipant):
        Understanding(tmp_path, llm=FakeLLM()).record_observation(make_episode(participant="p_typo"))
    assert not (tmp_path / "p_typo.sqlite").exists()


def test_data_dir_comes_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MIRROR_DATA_DIR", str(tmp_path / "elsewhere"))
    assert store.participant_path("p_lin") == tmp_path / "elsewhere" / "p_lin.sqlite"


# --------------------------------------------------------------------------- record_observation

def test_record_observation_stores_the_turn_as_received(mirror, tmp_path):
    ep = make_episode(surfaced_item_ids=["h_1"], response_mode=ResponseMode.OFFER_HYPOTHESIS)
    mirror.record_observation(ep)
    assert stored(tmp_path) == [ep]


def test_episodes_come_back_in_time_order_across_simulated_days(mirror, tmp_path):
    mirror.record_observation(make_episode("ep_1", 0))
    clock.advance(minutes=2)
    mirror.record_observation(make_episode("ep_2", 1))
    clock.advance(days=3)
    mirror.record_observation(make_episode("ep_3", 0, conversation="c_2", initiated_by="mirror",
                                           response_mode=ResponseMode.CHECK_IN))
    eps = stored(tmp_path)
    assert [e.id for e in eps] == ["ep_1", "ep_2", "ep_3"]
    assert eps[2].at - eps[0].at == timedelta(days=3, minutes=2)

    conn = store.open_participant("p_lin", tmp_path)
    assert [e.id for e in episodic.list_episodes(conn, conversation_id="c_1")] == ["ep_1", "ep_2"]
    assert [e.id for e in episodic.list_episodes(conn, since=T0 + timedelta(days=1))] == ["ep_3"]
    conn.close()


def test_an_episode_from_the_simulated_future_is_refused(mirror, tmp_path):
    with pytest.raises(episodic.EpisodeRejected, match="clock"):
        mirror.record_observation(make_episode(at=T0 + timedelta(seconds=1)))
    clock.advance(seconds=1)
    mirror.record_observation(make_episode(at=T0 + timedelta(seconds=1)))
    assert len(stored(tmp_path)) == 1


def test_the_same_episode_twice_is_stored_once(mirror, tmp_path):
    ep = make_episode()
    mirror.record_observation(ep)
    mirror.record_observation(ep)      # a background retry
    assert stored(tmp_path) == [ep]


def test_a_conflicting_episode_is_refused(mirror, tmp_path):
    mirror.record_observation(make_episode("ep_1", 0))
    with pytest.raises(episodic.EpisodeRejected):
        mirror.record_observation(make_episode("ep_1", 0, user_text="something else"))   # same id
    with pytest.raises(episodic.EpisodeRejected):
        mirror.record_observation(make_episode("ep_2", 0))                               # same turn
    assert [e.id for e in stored(tmp_path)] == ["ep_1"]


def test_an_episode_for_another_participant_is_refused(mirror, tmp_path):
    store.create_participant("p_sam", "UTC", tmp_path)
    conn = store.open_participant("p_sam", tmp_path)
    with pytest.raises(episodic.EpisodeRejected, match="belongs to p_sam"):
        episodic.save_episode(conn, make_episode(participant="p_lin"))
    conn.close()


def test_stored_episodes_cannot_be_edited(mirror, tmp_path):
    mirror.record_observation(make_episode())
    conn = store.open_participant("p_lin", tmp_path)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE episode SET user_text = 'rewritten'")
    conn.close()
