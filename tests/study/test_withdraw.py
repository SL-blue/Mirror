"""The withdraw flow (src/study/withdraw.py) and the readable copy (decision 0025).

The end-to-end test is the definition-of-done check for study infrastructure: a throwaway participant's data is
exported, deleted, and confirmed gone, and the registry row exists.
"""

import html
import threading
import time
from datetime import datetime, timezone

import pytest

from src import clock
from src.interaction import checkins, store
from src.interaction.background import InlineBackground, ThreadBackground
from src.interaction.turn import TurnDeps, turn_lock
from src.study import access, consent, readable_export, registry, withdraw
from src.understanding import store as participant_files
from src.understanding.service import Understanding

PID = "p_wd"


@pytest.fixture
def deps(tmp_path):
    clock.freeze(datetime(2026, 12, 10, 20, 0, tzinfo=timezone.utc))
    data = tmp_path / "participants"
    participant_files.create_participant(PID, "America/New_York", data)
    return TurnDeps(understanding=Understanding(data), safety_llm=None, director_llm=None, voice_llm=None,
                    data_dir=data, background=InlineBackground(), registry_path=tmp_path / "registry.sqlite")


def _consent(deps):
    conn = store.open_participant(PID, deps.data_dir)
    try:
        consent.accept(conn, PID, consent.CONSENT_VERSION, deps.registry_path)
        token = access.issue(conn, PID)
        with conn:
            _seed(conn)
    finally:
        conn.close()
    return token


def _seed(conn):
    conn.execute("INSERT INTO conversation_turn (id, participant_id, conversation_id, turn_index, episode_id, "
                 "user_text, assistant_text, response_mode, initiated_by, at) VALUES "
                 "('ct_1', ?, 'c_1', 0, 'ep_1', 'Skipped the gym <again>', 'That sounds frustrating.', "
                 "'reflect', 'user', '2026-12-10T19:00:00+00:00')", (PID,))
    conn.execute("INSERT INTO rating (id, participant_id, episode_id, at, helpful, intrusive, comment, "
                 "trigger_kind) VALUES ('rt_1', ?, 'ep_1', '2026-12-10T19:01:00+00:00', 4, 1, 'nice', 'random')",
                 (PID,))


def _reg(deps):
    conn = registry.open_registry(deps.registry_path)
    try:
        return registry.get(conn, PID)
    finally:
        conn.close()


def _gone(deps):
    main = participant_files.participant_path(PID, deps.data_dir)
    return not any(main.with_name(main.name + s).exists() for s in ("", "-wal", "-shm", "-journal"))


def test_end_to_end_copy_delete_confirm_and_registry(deps, tmp_path):
    token = _consent(deps)
    result = withdraw.withdraw(PID, deps, copy=True, export_dir=tmp_path / "exports")
    assert result.deleted and result.in_registry and result.problem is None
    assert _gone(deps)
    with pytest.raises(LookupError):
        store.open_participant(PID, deps.data_dir)
    assert not access.check(PID, token, deps.data_dir)
    row = _reg(deps)
    assert row.withdrawn_at and row.data_deleted_at and row.export_made_at
    page = result.copy_path.read_text(encoding="utf-8")
    assert result.copy_path.parent == tmp_path / "exports"
    assert "Skipped the gym &lt;again&gt;" in page and "<again>" not in page             # escaped
    assert "That sounds frustrating." in page and "helpful 4/5, intrusive 1/5" in page
    assert readable_export.MISSING_UNDERSTANDING.split(".")[0] in page   # until A adds export_readable


def test_the_copy_opens_with_a_plain_note_before_any_belief(deps, tmp_path):
    """Decision 0025: guesses, many unsure, most never said, some may be wrong or uncomfortable to read."""
    _consent(deps)
    page = withdraw.withdraw(PID, deps, copy=True, export_dir=tmp_path / "exports").copy_path.read_text("utf-8")
    note = html.escape(readable_export.BEFORE_YOU_READ)
    assert note in page
    assert page.index(note) < page.index("<h2>Your conversations</h2>") < page.index("What Mirror believed about you</h2>")
    for words in ("guesses", "unsure", "never said to you", "wrong", "uncomfortable"):
        assert words in readable_export.BEFORE_YOU_READ


def test_without_a_copy_nothing_is_written_outside(deps, tmp_path):
    _consent(deps)
    result = withdraw.withdraw(PID, deps, copy=False, export_dir=tmp_path / "exports")
    assert result.deleted and result.copy_path is None and not (tmp_path / "exports").exists()
    assert _reg(deps).export_made_at is None


def test_running_it_again_is_safe(deps, tmp_path):
    _consent(deps)
    first = withdraw.withdraw(PID, deps, copy=False)
    deleted_at = _reg(deps).data_deleted_at
    clock.advance(minutes=5)
    again = withdraw.withdraw(PID, deps, copy=True, export_dir=tmp_path / "exports")
    assert first.deleted and again.deleted and again.copy_path is None     # nothing left to copy
    assert _reg(deps).data_deleted_at == deleted_at                         # the first time is kept


def test_a_participant_who_never_consented_is_still_deleted(deps):
    result = withdraw.withdraw(PID, deps, copy=False)
    assert result.deleted and not result.in_registry and _gone(deps)


def test_it_waits_for_a_running_turn(deps):
    _consent(deps)
    lock = turn_lock(PID)
    lock.acquire()
    released = []

    def finish_turn():
        time.sleep(0.3)
        released.append(time.monotonic())
        lock.release()

    threading.Thread(target=finish_turn).start()
    result = withdraw.withdraw(PID, deps, copy=False)
    assert result.deleted and released and time.monotonic() >= released[0]


def test_a_turn_that_doesnt_finish_leaves_the_gate_closed_and_a_retry_completes(deps):
    _consent(deps)
    lock = turn_lock(PID)
    lock.acquire()
    try:
        with pytest.raises(withdraw.WithdrawBusy):
            withdraw.withdraw(PID, deps, copy=False, lock_timeout=0.05)
    finally:
        lock.release()
    conn = store.open_participant(PID, deps.data_dir)
    try:
        assert not consent.is_active(conn, PID)                      # the gate closed before waiting
    finally:
        conn.close()
    assert _reg(deps).withdrawn_at and _reg(deps).data_deleted_at is None
    assert checkins.participant_ids(deps.data_dir, deps.registry_path, require_consent=True) == []
    assert withdraw.withdraw(PID, deps, copy=False).deleted


def test_it_waits_for_queued_background_work_for_that_participant(deps):
    _consent(deps)
    pool = ThreadBackground(max_workers=1)
    events = []

    def slow_record():
        time.sleep(0.3)
        store.open_participant(PID, deps.data_dir).close()          # would fail if the file were already gone
        events.append("background done")

    class RecordingFiles:
        def delete_participant(self, pid):
            events.append("delete")
            return deps.understanding.delete_participant(pid)

    pool.submit(slow_record, key=PID)
    deps.background = pool
    try:
        result = withdraw.withdraw(PID, deps, copy=False, files=RecordingFiles())
    finally:
        pool.shutdown()
    assert result.deleted and events == ["background done", "delete"]


def test_wait_idle_counts_per_participant():
    pool = ThreadBackground(max_workers=2)
    gate = threading.Event()
    pool.submit(gate.wait, key="p_other")
    assert pool.wait_idle(PID, 0.01)                                # nothing queued for this one
    assert not pool.wait_idle("p_other", 0.05)
    gate.set()
    assert pool.wait_idle("p_other", 2)
    pool.shutdown()


def test_a_failed_deletion_is_reported_and_not_recorded_as_done(deps):
    _consent(deps)

    class Broken:
        def delete_participant(self, pid):
            raise OSError("disk says no")

    result = withdraw.withdraw(PID, deps, copy=False, files=Broken())
    assert not result.deleted and "disk says no" in result.problem
    assert _reg(deps).withdrawn_at and _reg(deps).data_deleted_at is None
    assert withdraw.withdraw(PID, deps, copy=False).deleted and _reg(deps).data_deleted_at


def test_a_deletion_that_leaves_a_side_file_is_not_done(deps):
    _consent(deps)
    main = participant_files.participant_path(PID, deps.data_dir)

    class LeavesWal:
        def delete_participant(self, pid):
            out = deps.understanding.delete_participant(pid)
            main.with_name(main.name + "-wal").write_bytes(b"x")
            return out

    result = withdraw.withdraw(PID, deps, copy=False, files=LeavesWal())
    assert not result.deleted and "-wal" in result.problem and _reg(deps).data_deleted_at is None


def test_the_understanding_halfs_own_export_is_used_when_it_exists(deps, tmp_path):
    _consent(deps)

    class WithReadable(Understanding):
        def export_readable(self, pid):
            return {"beliefs": [{"statement": "Mornings are hard <b>", "history": ["created", "raised"]}],
                    "facts": []}

    deps.understanding = WithReadable(deps.data_dir)
    page = withdraw.withdraw(PID, deps, copy=True, export_dir=tmp_path / "x").copy_path.read_text()
    assert "Mornings are hard &lt;b&gt;" in page and readable_export.MISSING_UNDERSTANDING[:30] not in page
