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
