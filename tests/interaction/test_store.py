"""src/interaction/store.py: preferences (with their change log), interaction_state and director_log."""

import json

import pytest

from src import clock
from src.interaction import store
from src.interaction.store import DirectorLogRow, InteractionState, LastRaised, Preferences
from src.understanding import store as participant_files

PID = "p_lin"


@pytest.fixture
def c(tmp_path, frozen):
    participant_files.create_participant(PID, "America/New_York", tmp_path)
    conn = store.open_participant(PID, tmp_path)
    yield conn
    conn.close()


def test_unknown_participant_is_a_lookup_error(tmp_path):
    with pytest.raises(LookupError):
        store.open_participant("p_nobody", tmp_path)


def test_defaults_before_any_setting(c):
    assert store.get_preferences(c, PID) == Preferences("normal", "gentle", "on")


def test_first_save_logs_every_field_then_only_changes(c):
    store.set_preferences(c, PID, directness="direct")
    rows = c.execute("SELECT field, old, new FROM preference_change ORDER BY field").fetchall()
    assert [tuple(r) for r in rows] == [("checkins", None, "on"), ("directness", None, "direct"),
                                        ("interpretations", None, "normal")]
    clock.advance(hours=1)
    prefs = store.set_preferences(c, PID, interpretations="none", directness="direct")   # directness unchanged
    assert prefs == Preferences("none", "direct", "on") == store.get_preferences(c, PID)
    last = c.execute("SELECT field, old, new FROM preference_change ORDER BY at DESC, rowid DESC LIMIT 1").fetchone()
    assert tuple(last) == ("interpretations", "normal", "none")
    assert c.execute("SELECT COUNT(*) FROM preference_change").fetchone()[0] == 4


@pytest.mark.parametrize("change", [dict(interpretations="lots"), dict(mood="happy")])
def test_bad_preference_values_are_refused(c, change):
    with pytest.raises(ValueError):
        store.set_preferences(c, PID, **change)


def test_state_round_trips_and_updates_only_given_fields(c):
    assert store.get_state(c, PID) == InteractionState()
    store.update_state(c, PID, last_raised=LastRaised("h_1", "ep_1", 4), current_conversation_id="c_1")
    store.update_state(c, PID, repair_block_turns_left=2, last_checkin_at=clock.now())
    s = store.get_state(c, PID)
    assert s == InteractionState(LastRaised("h_1", "ep_1", 4), 2, clock.now(), "c_1")
    store.update_state(c, PID, last_raised=None)                     # cleared once the reaction is labeled
    assert store.get_state(c, PID).last_raised is None and store.get_state(c, PID).repair_block_turns_left == 2


def test_director_log_stores_ids_and_json(c):
    store.write_director_log(c, DirectorLogRow(
        participant_id=PID, episode_id="ep_1", turn_index=0, safety_step0=False,
        candidates_before=["h_1", "h_2", "f_1"], filtered=[{"id": "h_2", "rule": "HR-3"}],
        candidates_after=["h_1", "f_1"], decision={"response_mode": "reflect"}, models={"director": "fake"}))
    row = c.execute("SELECT * FROM director_log").fetchone()
    assert json.loads(row["filtered"]) == [{"id": "h_2", "rule": "HR-3"}] and row["fallback_applied"] == 0
    with pytest.raises(Exception):
        store.write_director_log(c, DirectorLogRow(participant_id=PID, episode_id="ep_1", turn_index=0,
                                                   safety_step0=False, decision={}))


def test_safety_check_failed_needs_a_safety_turn(c):
    """Migration 0009: the flag is stored, and only on a turn whose step 0 made it SAFETY."""
    import sqlite3
    store.write_director_log(c, DirectorLogRow(participant_id=PID, episode_id="ep_1", turn_index=0,
                                               safety_step0=True, safety_check_failed=True))
    assert store.get_director_log(c, "ep_1")["safety_check_failed"] is True
    with pytest.raises(sqlite3.IntegrityError):
        store.write_director_log(c, DirectorLogRow(participant_id=PID, episode_id="ep_2", turn_index=1,
                                                   safety_step0=False, decision={"response_mode": "reflect"},
                                                   safety_check_failed=True))


# --------------------------------------------------------------------------- conversation_turn + commit_turn

def _turn(i, conv="c_1", **over):
    base = dict(conversation_id=conv, turn_index=i, episode_id=f"ep_{conv}_{i}", user_text=f"user {i}",
                assistant_text=f"mirror {i}", response_mode="reflect")
    base.update(over)
    return store.TurnRow(**base)


def _log_for(turn):
    return DirectorLogRow(participant_id=PID, episode_id=turn.episode_id, turn_index=turn.turn_index,
                          safety_step0=False, decision={"response_mode": "reflect"})


def test_commit_turn_writes_turn_log_and_state_together(c):
    t = _turn(0)
    state = store.commit_turn(c, PID, t, _log_for(t), repair_block_turns_left=2, current_conversation_id="c_1")
    assert state.repair_block_turns_left == 2 and state.current_conversation_id == "c_1"
    assert store.get_state(c, PID) == state
    assert store.get_director_log(c, t.episode_id)["decision"] == {"response_mode": "reflect"}
    assert [r.user_text for r in store.recent_turns(c, "c_1")] == ["user 0"]
    assert store.next_turn_index(c, "c_1") == 1 and store.next_turn_index(c, "c_other") == 0
    assert store.conversation_of(c, t.episode_id) == "c_1" and store.conversation_of(c, "ep_nope") is None


def test_commit_turn_is_all_or_nothing(c):
    t = _turn(0)
    store.write_director_log(c, _log_for(t))            # a log row for this episode already exists
    with pytest.raises(Exception):
        store.commit_turn(c, PID, t, _log_for(t), repair_block_turns_left=2)
    assert store.recent_turns(c, "c_1") == []
    assert store.get_state(c, PID).repair_block_turns_left == 0


def test_commit_turn_refuses_a_mismatched_log(c):
    with pytest.raises(ValueError):
        store.commit_turn(c, PID, _turn(0), _log_for(_turn(1)))


def test_recent_turns_are_the_last_n_oldest_first(c):
    for i in range(5):
        clock.advance(minutes=1)
        t = _turn(i)
        store.commit_turn(c, PID, t, _log_for(t))
    assert [r.turn_index for r in store.recent_turns(c, "c_1", limit=3)] == [2, 3, 4]
