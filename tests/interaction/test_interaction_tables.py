"""Migration 0004: the interaction tables and the rules the database enforces (docs/schema.md, Person B)."""

import json
import sqlite3

import pytest

from src import db

PID = "p_test"
AT = "2026-12-01T09:00:00.000000+00:00"
TABLES = {"interaction_state", "director_log", "preferences", "preference_change", "checkin", "rating", "rating_skip",
          "consent", "conversation_turn"}


@pytest.fixture
def c(conn):
    conn.execute("INSERT INTO participant (id, timezone, created_at) VALUES (?, 'America/New_York', ?)", (PID, AT))
    conn.commit()
    return conn


def _ins(conn, table, **cols):
    keys = ", ".join(cols)
    conn.execute(f"INSERT INTO {table} ({keys}) VALUES ({', '.join('?' * len(cols))})", tuple(cols.values()))


def test_all_interaction_tables_exist(conn):
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert TABLES <= names
    assert "registry" not in names          # the registry lives outside the participant file


def test_migrating_again_is_a_no_op(tmp_path, frozen):
    path = tmp_path / "p_x.sqlite"
    db.open_participant_db(path).close()
    again = db.open_participant_db(path)
    assert db.apply_migrations(again) == []
    assert again.execute("SELECT name FROM schema_migrations WHERE version = 4").fetchone()[0] == "0004_interaction_tables.sql"
    again.close()


def test_no_table_has_a_visibility_column(conn):
    for t in TABLES:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({t})")}
        assert not cols & {"visible", "shown_to_user", "hidden"}, t


@pytest.mark.parametrize("value", ['{"item_id": "h_1"}', '"text"', '{"item_id": "h_1", "episode_id": "ep_1", "turn_index": "3"}'])
def test_interaction_state_last_raised_shape(c, value):
    with pytest.raises(sqlite3.IntegrityError):
        _ins(c, "interaction_state", participant_id=PID, last_raised=value)


def test_repair_block_cannot_go_negative(c):
    with pytest.raises(sqlite3.IntegrityError):
        _ins(c, "interaction_state", participant_id=PID, repair_block_turns_left=-1)


def test_interaction_state_accepts_a_good_row(c):
    _ins(c, "interaction_state", participant_id=PID, repair_block_turns_left=2,
         last_raised=json.dumps({"item_id": "h_1", "episode_id": "ep_1", "turn_index": 2}))


def _log(**over):
    row = dict(id="dl_1", participant_id=PID, episode_id="ep_1", turn_index=0, at=AT, safety_step0=0,
               decision='{"response_mode": "reflect"}')
    row.update(over)
    return row


def test_director_log_is_append_only_and_one_row_per_turn(c):
    _ins(c, "director_log", **_log())
    with pytest.raises(sqlite3.IntegrityError):
        _ins(c, "director_log", **_log(id="dl_2"))            # same episode
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        c.execute("UPDATE director_log SET turn_index = 1")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        c.execute("DELETE FROM director_log")


@pytest.mark.parametrize("over", [dict(filtered="{}"), dict(candidates_before="not json"), dict(safety_step0=2),
                                  dict(decision=None), dict(models="[]")])
def test_director_log_checks(c, over):
    with pytest.raises(sqlite3.IntegrityError):
        _ins(c, "director_log", **_log(**over))


def test_director_log_without_a_decision_only_for_a_step0_safety_turn(c):
    _ins(c, "director_log", **_log(decision=None, safety_step0=1))


@pytest.mark.parametrize("col, value", [("interpretations", "some"), ("directness", "blunt"), ("checkins", "yes")])
def test_preferences_enums(c, col, value):
    row = dict(participant_id=PID, interpretations="normal", directness="gentle", checkins="on", updated_at=AT)
    row[col] = value
    with pytest.raises(sqlite3.IntegrityError):
        _ins(c, "preferences", **row)


def test_preference_change_is_append_only(c):
    _ins(c, "preference_change", id="pc_1", participant_id=PID, field="directness", old=None, new="direct", at=AT)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        c.execute("UPDATE preference_change SET new = 'gentle'")
    with pytest.raises(sqlite3.IntegrityError):
        _ins(c, "preference_change", id="pc_2", participant_id=PID, field="mood", old=None, new="x", at=AT)


def test_checkin_sent_needs_sent_at_and_skips_have_none(c):
    base = dict(participant_id=PID, agenda_id="ag_1", at=AT)
    _ins(c, "checkin", id="ci_1", status="sent", sent_at=AT, conversation_id="c_1", **base)
    _ins(c, "checkin", id="ci_2", status="skipped_quiet_hours", **base)
    with pytest.raises(sqlite3.IntegrityError):
        _ins(c, "checkin", id="ci_3", status="sent", **base)
    with pytest.raises(sqlite3.IntegrityError):
        _ins(c, "checkin", id="ci_4", status="skipped_daily_limit", sent_at=AT, **base)
    with pytest.raises(sqlite3.IntegrityError):
        _ins(c, "checkin", id="ci_5", status="maybe", **base)


@pytest.mark.parametrize("over", [dict(helpful=0), dict(intrusive=6), dict(trigger_kind="always")])
def test_rating_scales(c, over):
    row = dict(id="rt_1", participant_id=PID, episode_id="ep_1", at=AT, helpful=3, intrusive=1, trigger_kind="raised")
    row.update(over)
    with pytest.raises(sqlite3.IntegrityError):
        _ins(c, "rating", **row)


def test_consent_withdrawal_not_before_acceptance(c):
    with pytest.raises(sqlite3.IntegrityError):
        _ins(c, "consent", participant_id=PID, consent_version="v0", accepted_at=AT,
             withdrawn_at="2026-11-30T09:00:00.000000+00:00")


# --------------------------------------------------------------------------- conversation_turn (migration 0005)

def _turn(**over):
    row = dict(id="ct_1", participant_id=PID, conversation_id="c_1", turn_index=0, episode_id="ep_1",
               user_text="hi", assistant_text="hello", response_mode="reflect", initiated_by="user", at=AT)
    row.update(over)
    return row


def test_conversation_turn_is_append_only_and_unique_per_index(c):
    _ins(c, "conversation_turn", **_turn())
    with pytest.raises(sqlite3.IntegrityError):
        _ins(c, "conversation_turn", **_turn(id="ct_2", episode_id="ep_2"))          # same (conversation, index)
    with pytest.raises(sqlite3.IntegrityError):
        _ins(c, "conversation_turn", **_turn(id="ct_3", turn_index=1))               # same episode
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        c.execute("UPDATE conversation_turn SET assistant_text = 'x'")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        c.execute("DELETE FROM conversation_turn")


@pytest.mark.parametrize("over", [dict(response_mode="lecture"), dict(initiated_by="system"),
                                  dict(turn_index=-1), dict(user_text=None)])
def test_conversation_turn_checks(c, over):
    with pytest.raises(sqlite3.IntegrityError):
        _ins(c, "conversation_turn", **_turn(**over))


def test_a_mirror_opener_has_no_user_text(c):
    _ins(c, "conversation_turn", **_turn(user_text=None, initiated_by="mirror", response_mode="check_in"))
