"""src/study/ratings.py: when to ask, and storing the answer (decision 0024)."""

import random

import pytest

from src.contract import ResponseMode
from src.interaction import policy_config as cfg
from src.interaction import store
from src.study import ratings
from src.understanding import store as participant_files

PID = "p_rt"


def _never(*_):
    raise AssertionError("rng drawn for a turn that raised something or was a safety turn")


def test_a_raise_always_asks_without_drawing():
    assert ratings.should_ask(ResponseMode.OFFER_HYPOTHESIS, "h_1", _never) == "raised"
    assert ratings.should_ask("check_in", "h_1", _never) == "raised"


def test_a_safety_turn_never_asks():
    assert ratings.should_ask(ResponseMode.SAFETY, None, lambda: 0.0) is None
    assert ratings.should_ask("safety", "h_1", _never) is None


def test_other_turns_ask_at_the_configured_rate():
    assert ratings.should_ask("reflect", None, lambda: cfg.RANDOM_RATING_RATE - 1e-9) == "random"
    assert ratings.should_ask("reflect", None, lambda: cfg.RANDOM_RATING_RATE) is None
    rng = random.Random(7).random
    share = sum(ratings.should_ask("listen", None, rng) == "random" for _ in range(20000)) / 20000
    assert abs(share - cfg.RANDOM_RATING_RATE) < 0.01


@pytest.fixture
def conn(tmp_path, frozen):
    participant_files.create_participant(PID, "America/New_York", tmp_path)
    c = store.open_participant(PID, tmp_path)
    for i, asked in enumerate(["raised", None, "random"]):
        store.commit_turn(c, PID, store.TurnRow("c_1", i, f"ep_{i}", f"msg {i}", f"reply {i}", "reflect"),
                          store.DirectorLogRow(PID, f"ep_{i}", i, False, decision={"response_mode": "reflect"},
                                               rating_asked=asked))
    yield c
    c.close()


def test_unanswered_lists_turns_that_asked(conn):
    assert ratings.unanswered(conn, "c_1") == {0, 2}
    ratings.record(conn, PID, "c_1", 0, 4, 2)
    assert ratings.unanswered(conn, "c_1") == {2}


def test_record_stores_the_trigger_and_accepts_only_once(conn):
    ratings.record(conn, PID, "c_1", 2, 5, 1, "  spot on  ")
    row = conn.execute("SELECT * FROM rating").fetchone()
    assert (row["episode_id"], row["helpful"], row["intrusive"], row["comment"], row["trigger_kind"]) == \
        ("ep_2", 5, 1, "spot on", "random")
    with pytest.raises(ratings.AlreadyRated):
        ratings.record(conn, PID, "c_1", 2, 1, 1)


def test_record_refuses_a_turn_that_didnt_ask_or_doesnt_exist(conn):
    with pytest.raises(ratings.NotAsked):
        ratings.record(conn, PID, "c_1", 1, 3, 3)
    with pytest.raises(LookupError):
        ratings.record(conn, PID, "c_1", 9, 3, 3)
    with pytest.raises(LookupError):
        ratings.record(conn, PID, "c_other", 0, 3, 3)


@pytest.mark.parametrize("helpful,intrusive,comment", [(0, 3, None), (3, 6, None), (3, 3, "x" * 1001)])
def test_record_refuses_bad_values(conn, helpful, intrusive, comment):
    with pytest.raises(ValueError):
        ratings.record(conn, PID, "c_1", 0, helpful, intrusive, comment)
    assert conn.execute("SELECT count(*) FROM rating").fetchone()[0] == 0


def test_an_empty_comment_is_stored_as_none(conn):
    ratings.record(conn, PID, "c_1", 0, 3, 3, "   ")
    assert conn.execute("SELECT comment FROM rating").fetchone()[0] is None
