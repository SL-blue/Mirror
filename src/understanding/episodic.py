"""The episodic log: each finished turn, stored exactly as received and never edited.

This is the raw record that every later step (fact extraction, hypothesis generation,
reflection) reads from. Nothing here interprets anything.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from src import clock, db
from src.contract import Episode


class EpisodeRejected(ValueError):
    """The episode can't be stored as given (wrong participant, dated in the future, or a conflict)."""


_COLUMNS = ("id", "participant_id", "conversation_id", "turn_index", "user_text", "assistant_text",
            "response_mode", "surfaced_item_ids", "initiated_by", "at")


def _to_row(e: Episode) -> tuple:
    return (e.id, e.participant_id, e.conversation_id, e.turn_index, e.user_text, e.assistant_text,
            e.response_mode.value, json.dumps(e.surfaced_item_ids), e.initiated_by, db.to_db_time(e.at))


def _from_row(row: sqlite3.Row) -> Episode:
    return Episode(
        id=row["id"], participant_id=row["participant_id"], conversation_id=row["conversation_id"],
        turn_index=row["turn_index"], user_text=row["user_text"], assistant_text=row["assistant_text"],
        response_mode=row["response_mode"], surfaced_item_ids=json.loads(row["surfaced_item_ids"]),
        initiated_by=row["initiated_by"], at=db.from_db_time(row["at"]),
    )


def save_episode(conn: sqlite3.Connection, episode: Episode) -> bool:
    """Store one turn. Returns True if it was new, False if this exact episode was already stored.

    Sending the same episode twice is harmless (record_observation may run in the background
    and be retried). A different episode with the same id, or the same conversation turn, is refused.
    """
    owner = conn.execute("SELECT id FROM participant").fetchone()
    if owner is None or owner["id"] != episode.participant_id:
        raise EpisodeRejected(f"episode {episode.id} is for {episode.participant_id}, "
                              f"but this file belongs to {owner['id'] if owner else 'nobody'}")
    if episode.at.tzinfo is None:
        raise EpisodeRejected(f"episode {episode.id} has a naive timestamp")
    if episode.at > clock.now():
        raise EpisodeRejected(f"episode {episode.id} is dated {episode.at.isoformat()}, after the simulated "
                              f"now {clock.now().isoformat()}; was the clock advanced?")

    existing = get_episode(conn, episode.id)
    if existing is not None:
        if existing == episode:
            return False
        raise EpisodeRejected(f"a different episode with id {episode.id} is already stored")

    try:
        with conn:
            conn.execute(f"INSERT INTO episode ({', '.join(_COLUMNS)}) VALUES ({', '.join('?' * len(_COLUMNS))})",
                         _to_row(episode))
    except sqlite3.IntegrityError as e:
        raise EpisodeRejected(f"episode {episode.id} conflicts with a stored turn: {e}") from e
    return True


def get_episode(conn: sqlite3.Connection, episode_id: str) -> Episode | None:
    row = conn.execute("SELECT * FROM episode WHERE id = ?", (episode_id,)).fetchone()
    return _from_row(row) if row else None


def list_episodes(conn: sqlite3.Connection, conversation_id: str | None = None,
                  since: datetime | None = None) -> list[Episode]:
    """Episodes in time order, optionally for one conversation and/or from `since` onwards."""
    sql, params = "SELECT * FROM episode WHERE 1 = 1", []
    if conversation_id is not None:
        sql += " AND conversation_id = ?"
        params.append(conversation_id)
    if since is not None:
        sql += " AND at >= ?"
        params.append(db.to_db_time(since))
    sql += " ORDER BY at, conversation_id, turn_index"
    return [_from_row(r) for r in conn.execute(sql, params)]
