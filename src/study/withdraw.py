"""Withdrawal: stop, optionally copy, delete, record, confirm (docs/study-protocol.md §5). Person B.

Used by the participant's Settings page (POST /api/participants/{id}/withdraw) and by the researcher
(`python -m src.api.dev withdraw <id> --app-stopped`, for "or by telling us" and to finish a withdrawal that failed
part-way). In order:

  1. close the gate: the registry's withdrawn_at, then consent.withdrawn_at in the file. From here every gated route
     refuses and the scheduler skips the participant (check-ins and nightly reflection stop);
  2. take the participant's turn lock, so a running turn, check-in or reflection finishes first, and hold it;
  3. wait until no background task for the participant is queued or running (record_observation,
     record_response with its retries, mark_agenda_done);
  4. the readable copy, if they want one (decision 0025), and the registry's export_made_at;
  5. Understanding.delete_participant (the understanding side takes its own lock and removes the side files);
  6. confirm: the file and its -wal, -shm and -journal are gone and opening it fails. Only then the registry's
     data_deleted_at.

Re-running it is safe: every step is skipped once done. If deleting or confirming fails, the registry keeps
withdrawn_at without data_deleted_at, and the result says so; the dev command finishes it.

Export and delete are the understanding side's public methods outside the contract (A's request in
docs/requests.md); they're reached through the small ParticipantFiles protocol below.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from src import clock, db
from src.interaction import store
from src.interaction.turn import TurnDeps, turn_lock
from src.study import readable_export, registry
from src.understanding import store as participant_files   # file paths only; no understanding table is read

log = logging.getLogger(__name__)

LOCK_TIMEOUT_S = 180.0          # a turn with several Claude calls; REVIEW
BACKGROUND_TIMEOUT_S = 300.0    # record_observation runs several Claude calls; REVIEW
SIDE_FILES = ("-wal", "-shm", "-journal")


class ParticipantFiles(Protocol):
    def delete_participant(self, participant_id: str) -> list[Path]: ...


class WithdrawBusy(RuntimeError):
    """A turn or background work for the participant didn't finish in time. The gate is already closed; retry."""


@dataclass(frozen=True)
class WithdrawResult:
    participant_id: str
    copy_path: Path | None          # the readable copy, if one was made
    deleted: bool                   # the file is confirmed gone and the registry says so
    in_registry: bool               # False if they never consented (nothing to record)
    problem: str | None = None


def _paths(participant_id: str, data_dir) -> list[Path]:
    main = participant_files.participant_path(participant_id, data_dir)
    return [main] + [main.with_name(main.name + s) for s in SIDE_FILES]


def _close_gate(participant_id: str, deps: TurnDeps) -> bool:
    """Step 1. Returns whether the participant is in the registry."""
    reg = registry.open_registry(deps.registry_path)
    try:
        in_registry = registry.get(reg, participant_id) is not None
        if in_registry:
            registry.record_withdrawal(reg, participant_id)
    finally:
        reg.close()
    try:
        conn = store.open_participant(participant_id, deps.data_dir)
    except LookupError:
        return in_registry                       # already deleted: a retry
    try:
        with db.write_transaction(conn):
            conn.execute("UPDATE consent SET withdrawn_at = ? WHERE participant_id = ? AND withdrawn_at IS NULL",
                         (db.to_db_time(clock.now()), participant_id))
    finally:
        conn.close()
    return in_registry


def withdraw(participant_id: str, deps: TurnDeps, *, copy: bool, export_dir: str | Path | None = None,
             files: ParticipantFiles | None = None, lock_timeout: float = LOCK_TIMEOUT_S,
             background_timeout: float = BACKGROUND_TIMEOUT_S) -> WithdrawResult:
    files = files or deps.understanding
    if not hasattr(files, "delete_participant"):
        raise TypeError("withdraw needs the understanding side's delete_participant (pass files=...)")
    participant_files.participant_path(participant_id, deps.data_dir)      # refuses a malformed id
    in_registry = _close_gate(participant_id, deps)

    lock = turn_lock(participant_id)
    if not lock.acquire(timeout=lock_timeout):
        raise WithdrawBusy(f"{participant_id}: a turn is still running; the gate is closed, retry the withdrawal")
    try:
        if not deps.background.wait_idle(participant_id, background_timeout):
            raise WithdrawBusy(f"{participant_id}: background work is still running; retry the withdrawal")

        copy_path = None
        if copy and _paths(participant_id, deps.data_dir)[0].exists():
            conn = store.open_participant(participant_id, deps.data_dir)
            try:
                copy_path = readable_export.write(conn, deps.understanding, participant_id, export_dir)
            finally:
                conn.close()
            if in_registry:
                reg = registry.open_registry(deps.registry_path)
                try:
                    registry.record_export(reg, participant_id)
                finally:
                    reg.close()

        problem = None
        if _paths(participant_id, deps.data_dir)[0].exists():
            try:
                files.delete_participant(participant_id)
            except Exception as e:                  # recorded, never hidden: the registry shows it isn't done
                log.exception("deleting %s failed", participant_id)
                problem = f"deletion failed: {type(e).__name__}: {e}"[:300]
        left = [p for p in _paths(participant_id, deps.data_dir) if p.exists()]
        if left and problem is None:
            problem = f"still on disk after deletion: {[p.name for p in left]}"
        if problem is None:
            try:
                store.open_participant(participant_id, deps.data_dir).close()
                problem = "the file could still be opened after deletion"
            except LookupError:
                pass
        if problem is not None:
            return WithdrawResult(participant_id, copy_path, False, in_registry, problem)

        if in_registry:
            reg = registry.open_registry(deps.registry_path)
            try:
                registry.record_deletion(reg, participant_id)
            finally:
                reg.close()
        return WithdrawResult(participant_id, copy_path, True, in_registry)
    finally:
        lock.release()
