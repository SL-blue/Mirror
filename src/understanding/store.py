"""Where each participant's SQLite file lives, and how it is created and opened.

One participant = one file: data/participants/<participant_id>.sqlite by default
(set MIRROR_DATA_DIR to put the files somewhere else). Deleting a participant's data
means deleting their file; exporting means copying it.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src import clock, db, settings

DEFAULT_DATA_DIR = Path("data") / "participants"
_ID = re.compile(r"^p_[A-Za-z0-9_-]{1,64}$")   # also keeps ids safe to use as file names


class UnknownParticipant(LookupError):
    pass


def data_dir(override: str | Path | None = None) -> Path:
    return Path(override or settings.get("MIRROR_DATA_DIR") or DEFAULT_DATA_DIR)


def participant_path(participant_id: str, directory: str | Path | None = None) -> Path:
    if not _ID.match(participant_id):
        raise ValueError(f"participant ids look like p_<letters, digits, _ or ->: {participant_id!r}")
    return data_dir(directory) / f"{participant_id}.sqlite"


def create_participant(participant_id: str, timezone: str, directory: str | Path | None = None,
                       study_arm: str | None = None) -> Path:
    """Create a participant's file and their participant row. Refuses if the file already exists."""
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ValueError(f"not an IANA time zone name: {timezone!r}") from e
    path = participant_path(participant_id, directory)
    if path.exists():
        raise FileExistsError(f"participant {participant_id} already has a file: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = db.open_participant_db(path)
    try:
        with conn:
            conn.execute("INSERT INTO participant (id, timezone, created_at, study_arm) VALUES (?, ?, ?, ?)",
                         (participant_id, timezone, db.to_db_time(clock.now()), study_arm))
    finally:
        conn.close()
    return path


def open_participant(participant_id: str, directory: str | Path | None = None) -> sqlite3.Connection:
    """Open an existing participant's file (migrating it if needed). Never creates one."""
    path = participant_path(participant_id, directory)
    if not path.exists():
        raise UnknownParticipant(f"no file for participant {participant_id} at {path}; create_participant() first")
    return db.open_participant_db(path)


# --------------------------------------------------------------------------- export and deletion (D6)

def export_participant(participant_id: str, destination: str | Path, directory: str | Path | None = None) -> Path:
    """Copy everything stored for a participant (both sides' tables) into one SQLite file.

    `destination` is a file path, or an existing folder (the file is then named <id>-export-<UTC time>.sqlite).
    Uses SQLite's backup API, so the copy is consistent even if another connection is writing.
    Never overwrites a file, and never touches the original. Returns the path written.
    """
    source = participant_path(participant_id, directory)
    if not source.exists():
        raise UnknownParticipant(f"no file for participant {participant_id} at {source}")
    target = Path(destination)
    if target.is_dir():
        stamp = clock.now().astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target = target / f"{participant_id}-export-{stamp}.sqlite"
    if target.exists():
        raise FileExistsError(f"export target already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
        ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
        row = dst.execute("SELECT id FROM participant").fetchone()
    finally:
        dst.close()
        src.close()
    if ok != "ok" or row is None or row[0] != participant_id:
        target.unlink(missing_ok=True)
        raise RuntimeError(f"export of {participant_id} failed its check ({ok!r}); nothing was written")
    return target


def delete_participant(participant_id: str, directory: str | Path | None = None) -> list[Path]:
    """Delete a participant's file and SQLite's side files (-wal, -shm, -journal), then confirm they're gone.

    Close every connection to the file first (on Windows an open file can't be deleted). Raises
    UnknownParticipant if there is no file, and RuntimeError if anything is still there afterwards.
    Recording the deletion (the study registry) is the caller's job: the record can't live in this file.
    Returns the paths removed.
    """
    path = participant_path(participant_id, directory)
    if not path.exists():
        raise UnknownParticipant(f"no file for participant {participant_id} at {path}")
    candidates = [path] + [path.with_name(path.name + suffix) for suffix in ("-wal", "-shm", "-journal")]
    removed = []
    for p in candidates:
        if p.exists():
            p.unlink()
            removed.append(p)
    left = [p for p in candidates if p.exists()]
    if left:
        raise RuntimeError(f"participant {participant_id}: still on disk after deletion: {left}")
    return removed
