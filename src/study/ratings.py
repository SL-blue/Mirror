"""In-the-moment ratings (docs/study-protocol.md §6, decision 0024). Person B.

When to ask: after a turn where Mirror raised a belief (a check-in opener too), and after a random
RANDOM_RATING_RATE of other turns; never after a SAFETY turn; and at most once per conversation: once a turn in it
has asked, later turns don't, raised or not (decision 0024, amended 2026-12-07). The decision is stored with the turn
(director_log.rating_asked), so a rating is accepted only for a turn that asked, once. The page is told only that a
turn asks for a rating, never why: whether something was raised is not shown to the person.

The questions (the protocol's wording): "How helpful was this reply?" and "Did this reply feel intrusive?",
each 1 (not at all) to 5 (very), plus an optional comment.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Callable, Literal

from src import clock, db
from src.contract import ResponseMode
from src.interaction import policy_config as cfg

Asked = Literal["raised", "random"]
MAX_COMMENT_CHARS = 1000


class NotAsked(ValueError):
    """This turn didn't ask for a rating."""


class AlreadyRated(ValueError):
    """This turn already has a rating."""


def should_ask(mode: ResponseMode | str, raised_id: str | None, rng: Callable[[], float], *,
               already_asked: bool = False) -> Asked | None:
    """Whether this turn asks for a rating. `already_asked`: an earlier turn in this conversation asked
    (asked_in()); then nothing does. rng() is drawn only for a turn that could ask and didn't raise anything."""
    if already_asked or ResponseMode(mode) == ResponseMode.SAFETY:
        return None
    if raised_id is not None:
        return "raised"
    return "random" if rng() < cfg.RANDOM_RATING_RATE else None


def _turn(conn: sqlite3.Connection, conversation_id: str, turn_index: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT t.episode_id, d.rating_asked, (SELECT count(*) FROM rating r WHERE r.episode_id = t.episode_id) AS n "
        "FROM conversation_turn t LEFT JOIN director_log d ON d.episode_id = t.episode_id "
        "WHERE t.conversation_id = ? AND t.turn_index = ?", (conversation_id, turn_index)).fetchone()


def asked_in(conn: sqlite3.Connection, conversation_id: str) -> bool:
    """Whether any turn stored so far in this conversation asked for a rating (answered or not)."""
    return conn.execute(
        "SELECT 1 FROM conversation_turn t JOIN director_log d ON d.episode_id = t.episode_id "
        "WHERE t.conversation_id = ? AND d.rating_asked IS NOT NULL LIMIT 1", (conversation_id,)).fetchone() is not None


def unanswered(conn: sqlite3.Connection, conversation_id: str) -> set[int]:
    """Turn indexes in this conversation that asked for a rating and have none yet (the page shows the question)."""
    rows = conn.execute(
        "SELECT t.turn_index FROM conversation_turn t JOIN director_log d ON d.episode_id = t.episode_id "
        "WHERE t.conversation_id = ? AND d.rating_asked IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM rating r WHERE r.episode_id = t.episode_id)", (conversation_id,)).fetchall()
    return {r[0] for r in rows}


def record(conn: sqlite3.Connection, participant_id: str, conversation_id: str, turn_index: int,
           helpful: int, intrusive: int, comment: str | None = None) -> str:
    """Store the person's rating of one turn. Raises LookupError (no such turn), NotAsked, AlreadyRated, or
    ValueError (a score outside 1-5, a comment too long)."""
    for name, v in (("helpful", helpful), ("intrusive", intrusive)):
        if not isinstance(v, int) or not 1 <= v <= 5:
            raise ValueError(f"{name} must be 1 to 5")
    comment = (comment or "").strip() or None
    if comment is not None and len(comment) > MAX_COMMENT_CHARS:
        raise ValueError("comment too long")
    with db.write_transaction(conn):
        row = _turn(conn, conversation_id, turn_index)
        if row is None:
            raise LookupError("no such turn")
        if row["rating_asked"] is None:
            raise NotAsked("this reply didn't ask for a rating")
        if row["n"]:
            raise AlreadyRated("this reply is already rated")
        rating_id = f"rt_{uuid.uuid4().hex[:16]}"
        conn.execute("INSERT INTO rating (id, participant_id, episode_id, at, helpful, intrusive, comment, "
                     "trigger_kind) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (rating_id, participant_id, row["episode_id"], db.to_db_time(clock.now()), helpful, intrusive,
                      comment, row["rating_asked"]))
    return rating_id
