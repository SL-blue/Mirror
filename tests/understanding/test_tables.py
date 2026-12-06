"""D1: the understanding tables and the shared participant table (docs/schema.md).

Each design rule that the database itself enforces has a test here: the normal case goes in,
the broken case is refused.
"""

import json
import sqlite3
from datetime import timedelta

import pytest

from src import clock, db

UNDERSTANDING_TABLES = {"participant", "episode", "shared_fact", "hypothesis", "revision", "reaction", "agenda_item"}


# --------------------------------------------------------------------------- helpers

def now() -> str:
    return db.to_db_time(clock.now())


def add_participant(conn, pid="p_1"):
    conn.execute("INSERT INTO participant (id, timezone, created_at) VALUES (?, ?, ?)",
                 (pid, "America/New_York", now()))


def add_episode(conn, eid="ep_1", turn=0, surfaced=(), conversation="c_1"):
    conn.execute(
        "INSERT INTO episode (id, participant_id, conversation_id, turn_index, user_text, assistant_text,"
        " response_mode, surfaced_item_ids, at) VALUES (?, 'p_1', ?, ?, 'hi', 'hello', 'listen', ?, ?)",
        (eid, conversation, turn, json.dumps(list(surfaced)), now()))


def add_hypothesis(conn, hid="h_1", status="active", confidence=3, basis="Seen in ep_1 and ep_2.", **extra):
    cols = {"id": hid, "created_at": now(), "last_revised_at": now(), "type": "pattern",
            "category": "work", "content": "Delays starting writing tasks.", "status": status,
            "confidence": confidence, "basis": basis, **extra}
    conn.execute(f"INSERT INTO hypothesis ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                 tuple(cols.values()))


@pytest.fixture
def seeded(conn):
    add_participant(conn)
    add_episode(conn)
    return conn


def refused(conn, sql, params=()):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql, params)


# --------------------------------------------------------------------------- migrations

def test_all_d1_tables_exist(conn):
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert UNDERSTANDING_TABLES <= names


def test_migrations_are_recorded_with_clock_time_and_rerun_is_a_no_op(conn, frozen):
    rows = conn.execute("SELECT version, name, applied_at FROM schema_migrations ORDER BY version").fetchall()
    versions = [r["version"] for r in rows]
    # Every migration in the shared sequence, with no gaps; both sides add to it (decision 0016).
    assert versions[:3] == [1, 2, 3] and versions == list(range(1, len(versions) + 1))
    assert all(db.from_db_time(r["applied_at"]) == frozen for r in rows)
    assert db.apply_migrations(conn) == []


def test_reopening_a_file_keeps_its_data(tmp_path, frozen):
    path = tmp_path / "p.sqlite"
    c = db.open_participant_db(path)
    add_participant(c)
    c.commit()
    c.close()
    c = db.open_participant_db(path)
    assert c.execute("SELECT id FROM participant").fetchone()["id"] == "p_1"
    c.close()


def test_a_failing_migration_leaves_nothing_behind(tmp_path, frozen):
    mig = tmp_path / "migs"
    mig.mkdir()
    (mig / "0001_ok.sql").write_text("CREATE TABLE a (x INTEGER);")
    (mig / "0002_broken.sql").write_text("CREATE TABLE b (x INTEGER); THIS IS NOT SQL;")
    c = db.connect(tmp_path / "p.sqlite")
    with pytest.raises(sqlite3.Error):
        db.apply_migrations(c, mig)
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "a" in tables and "b" not in tables
    assert [r[0] for r in c.execute("SELECT version FROM schema_migrations")] == [1]


def test_duplicate_migration_numbers_are_refused(tmp_path):
    mig = tmp_path / "migs"
    mig.mkdir()
    (mig / "0001_a.sql").write_text("")
    (mig / "0001_b.sql").write_text("")
    with pytest.raises(ValueError):
        db.apply_migrations(db.connect(":memory:"), mig)


def test_foreign_keys_are_enforced(conn):
    add_participant(conn)
    refused(conn, "INSERT INTO shared_fact (id, subject, fact, source_episode_id, mentioned_at)"
                  " VALUES ('f_1', 'Mei', 'New job', 'ep_missing', ?)", (now(),))


def test_db_time_is_utc_text_that_sorts_in_time_order(frozen):
    a = db.to_db_time(frozen)
    b = db.to_db_time(frozen + timedelta(microseconds=1))
    assert a < b and a.endswith("+00:00")
    assert db.from_db_time(a) == frozen
    with pytest.raises(ValueError):
        db.to_db_time(frozen.replace(tzinfo=None))


# --------------------------------------------------------------------------- participant

def test_one_participant_per_file(conn):
    add_participant(conn)
    refused(conn, "INSERT INTO participant (id, timezone, created_at) VALUES ('p_2', 'UTC', ?)", (now(),))


# --------------------------------------------------------------------------- episode

def test_episode_round_trip(seeded):
    row = seeded.execute("SELECT * FROM episode WHERE id = 'ep_1'").fetchone()
    assert row["initiated_by"] == "user" and json.loads(row["surfaced_item_ids"]) == []


def test_episode_is_never_edited_or_deleted(seeded):
    refused(seeded, "UPDATE episode SET user_text = 'changed'")
    refused(seeded, "DELETE FROM episode")


def test_episode_rejects_unknown_mode_and_duplicate_turn(seeded):
    refused(seeded, "INSERT INTO episode (id, participant_id, conversation_id, turn_index, user_text,"
                    " assistant_text, response_mode, at) VALUES ('ep_x', 'p_1', 'c_9', 0, 'a', 'b', 'lecture', ?)",
            (now(),))
    with pytest.raises(sqlite3.IntegrityError):
        add_episode(seeded, eid="ep_2", turn=0)   # same conversation, same turn


# --------------------------------------------------------------------------- shared_fact

def test_fact_supersession_keeps_the_old_fact(seeded):
    q = ("INSERT INTO shared_fact (id, subject, fact, source_episode_id, mentioned_at, private, superseded_by)"
         " VALUES (?, 'Mei (sister)', ?, 'ep_1', ?, ?, ?)")
    seeded.execute(q, ("f_2", "Lives in Boston", now(), 0, None))
    seeded.execute(q, ("f_1", "Lives in Chicago", now(), 0, "f_2"))
    assert seeded.execute("SELECT COUNT(*) FROM shared_fact").fetchone()[0] == 2
    refused(seeded, q, ("f_3", "Health detail", now(), 2, None))   # private must be 0/1


# --------------------------------------------------------------------------- hypothesis (decision 0015)

def test_proposed_item_has_no_confidence(seeded):
    add_hypothesis(seeded, "h_p", status="proposed", confidence=None, basis=None)
    with pytest.raises(sqlite3.IntegrityError):
        add_hypothesis(seeded, "h_bad", status="proposed", confidence=2)


def test_active_item_needs_confidence_and_basis(seeded):
    add_hypothesis(seeded)
    with pytest.raises(sqlite3.IntegrityError):
        add_hypothesis(seeded, "h_nb", basis="  ")
    with pytest.raises(sqlite3.IntegrityError):
        add_hypothesis(seeded, "h_nc", confidence=None)


@pytest.mark.parametrize("level", [0, 6])
def test_confidence_is_the_five_level_scale(seeded, level):
    with pytest.raises(sqlite3.IntegrityError):
        add_hypothesis(seeded, confidence=level)


def test_superseded_by_is_set_exactly_when_superseded(seeded):
    add_hypothesis(seeded, "h_new")
    add_hypothesis(seeded, "h_old", status="superseded", superseded_by="h_new")
    with pytest.raises(sqlite3.IntegrityError):
        add_hypothesis(seeded, "h_x", status="superseded")
    with pytest.raises(sqlite3.IntegrityError):
        add_hypothesis(seeded, "h_y", superseded_by="h_new")


def test_unknown_status_and_tentatively_held_are_refused(seeded):
    with pytest.raises(sqlite3.IntegrityError):
        add_hypothesis(seeded, status="tentatively_held")


def test_rejection_lowers_confidence_and_the_item_stays(seeded):
    """Feedback is evidence: confidence goes down and status stays active (U-002, U-008 at the table level)."""
    add_hypothesis(seeded)
    seeded.execute("UPDATE hypothesis SET confidence = 2, basis = basis || ' Rejected: \"that''s not it\".'"
                   " WHERE id = 'h_1'")
    row = seeded.execute("SELECT status, confidence FROM hypothesis WHERE id = 'h_1'").fetchone()
    assert (row["status"], row["confidence"]) == ("active", 2)
    refused(seeded, "DELETE FROM hypothesis WHERE id = 'h_1'")


def test_sensitivity_json_shape(seeded):
    good = {"description": "She has called herself lazy about this.", "types": ["self-image-touch"],
            "trajectory": "unclear"}
    add_hypothesis(seeded, "h_s", sensitivity=json.dumps(good))
    no_trajectory = {k: v for k, v in good.items() if k != "trajectory"}
    for i, bad in enumerate([{**good, "types": []}, {**good, "trajectory": "worse"},
                             {"types": ["x"], "trajectory": "stable"}, no_trajectory,
                             {**good, "types": "self-image-touch"}]):
        with pytest.raises(sqlite3.IntegrityError):
            add_hypothesis(seeded, f"h_bad{i}", sensitivity=json.dumps(bad))
    with pytest.raises(sqlite3.IntegrityError):
        add_hypothesis(seeded, "h_notjson", sensitivity="tender")


def test_json_list_columns_must_be_arrays(seeded):
    for i, bad in enumerate(["not json", '{"a": 1}', '"ep_1"']):
        with pytest.raises(sqlite3.IntegrityError):
            add_hypothesis(seeded, f"h_ev{i}", supporting_evidence=bad)


def test_no_visibility_columns_anywhere(conn):
    """Principle 2: visibility is computed at runtime, never stored."""
    for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
        for col in conn.execute(f"PRAGMA table_info({table})"):
            name = col["name"].lower()
            assert not any(w in name for w in ("visible", "shown", "hidden", "surface_ok")), (table, name)


# --------------------------------------------------------------------------- revision

def test_revision_is_append_only_and_traceable(seeded):
    add_hypothesis(seeded)
    seeded.execute("INSERT INTO revision (id, item_id, at, field, old, new, trigger_kind, trigger_id, note)"
                   " VALUES ('rev_1', 'h_1', ?, 'confidence', '3', '2', 'episode', 'ep_1', 'rejected')", (now(),))
    refused(seeded, "UPDATE revision SET note = 'edited'")
    refused(seeded, "DELETE FROM revision")
    # episode/reaction triggers must name the episode or reaction
    refused(seeded, "INSERT INTO revision (id, item_id, at, field, trigger_kind)"
                    " VALUES ('rev_2', 'h_1', ?, 'basis', 'reaction')", (now(),))
    # reflection runs may have no trigger id
    seeded.execute("INSERT INTO revision (id, item_id, at, field, old, new, trigger_kind)"
                   " VALUES ('rev_3', 'h_1', ?, 'status', '\"active\"', '\"retracted\"', 'reflection')", (now(),))


# --------------------------------------------------------------------------- reaction

def test_reaction_keeps_user_words_and_is_append_only(seeded):
    add_hypothesis(seeded)
    q = ("INSERT INTO reaction (id, hypothesis_id, episode_id, conversation_id, kind, user_words, labeled_by, at)"
         " VALUES (?, 'h_1', ?, 'c_1', ?, ?, ?, ?)")
    seeded.execute(q, ("rx_1", "ep_1", "rejected", "that's not it", "llm", now()))
    seeded.execute(q, ("rx_2", None, "rejected", "this is wrong", "user", now()))   # beliefs-view click
    refused(seeded, q, ("rx_3", None, "rejected", "no", "llm", now()))   # llm label needs the raising turn
    refused(seeded, q, ("rx_4", "ep_1", "furious", "no", "llm", now()))
    refused(seeded, "UPDATE reaction SET kind = 'accepted'")
    refused(seeded, "DELETE FROM reaction")


# --------------------------------------------------------------------------- agenda_item

AGENDA = ("INSERT INTO agenda_item (id, description, lifecycle_mode, due_at, expires_at, review_at,"
          " created_at, status, closed_at) VALUES (?, 'Ask how the advisor meeting went', ?, ?, ?, ?, ?, ?, ?)")


def test_time_bounded_needs_expiry_and_persistent_needs_review(seeded):
    t, later = now(), db.to_db_time(clock.now() + timedelta(days=3))
    seeded.execute(AGENDA, ("ag_1", "time-bounded", t, later, None, t, "open", None))
    seeded.execute(AGENDA, ("ag_2", "persistent", None, None, later, t, "open", None))
    refused(seeded, AGENDA, ("ag_3", "time-bounded", t, None, None, t, "open", None))
    refused(seeded, AGENDA, ("ag_4", "persistent", None, None, None, t, "open", None))
    refused(seeded, AGENDA, ("ag_5", "persistent", None, later, later, t, "open", None))   # no expiry on persistent


def test_closing_an_agenda_item_records_when(seeded):
    t, later = now(), db.to_db_time(clock.now() + timedelta(days=3))
    seeded.execute(AGENDA, ("ag_1", "time-bounded", t, later, None, t, "open", None))
    refused(seeded, "UPDATE agenda_item SET status = 'done' WHERE id = 'ag_1'")
    clock.advance(days=1)
    seeded.execute("UPDATE agenda_item SET status = 'done', closed_at = ? WHERE id = 'ag_1'", (now(),))
    refused(seeded, AGENDA, ("ag_2", "time-bounded", t, later, None, t, "stale", None))
