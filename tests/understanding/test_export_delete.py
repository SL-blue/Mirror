"""D6: export (a consistent copy of the participant's file) and deletion (the file is gone, confirmed)."""

import sqlite3

import pytest

from src import clock
from src.contract import Episode, ResponseMode
from src.llm import FakeLLM
from src.understanding import store
from src.understanding.service import Understanding


@pytest.fixture
def mirror(tmp_path, frozen):
    store.create_participant("p_sam", "America/Los_Angeles", tmp_path / "data")
    m = Understanding(tmp_path / "data", llm=FakeLLM())
    m.record_observation(Episode(id="ep_1", participant_id="p_sam", conversation_id="c_1", turn_index=1,
                                 user_text="Dad's surgery went fine.", assistant_text="Glad to hear it.",
                                 response_mode=ResponseMode.REFLECT, at=clock.now()))
    return m


def test_export_copies_everything_into_a_new_file(mirror, tmp_path):
    (tmp_path / "exports").mkdir()
    named = mirror.export_participant("p_sam", tmp_path / "exports")       # an existing folder: a dated name
    assert named.name == "p_sam-export-20261201T090000Z.sqlite"
    c = sqlite3.connect(named)
    try:
        assert c.execute("SELECT user_text FROM episode").fetchone()[0] == "Dad's surgery went fine."
        assert c.execute("SELECT id FROM participant").fetchone()[0] == "p_sam"
    finally:
        c.close()
    assert store.participant_path("p_sam", tmp_path / "data").exists()    # the original is untouched


def test_export_never_overwrites(mirror, tmp_path):
    target = tmp_path / "copy.sqlite"
    target.write_text("someone else's file")
    with pytest.raises(FileExistsError):
        mirror.export_participant("p_sam", target)
    assert target.read_text() == "someone else's file"


def test_delete_removes_the_file_and_confirms(mirror, tmp_path):
    path = store.participant_path("p_sam", tmp_path / "data")
    side = path.with_name(path.name + "-wal")
    side.write_bytes(b"")
    removed = mirror.delete_participant("p_sam")
    assert set(removed) == {path, side} and not path.exists() and not side.exists()
    with pytest.raises(store.UnknownParticipant):                          # every later call refuses
        mirror.recall("p_sam", "surgery")
    with pytest.raises(store.UnknownParticipant):
        mirror.delete_participant("p_sam")


def test_export_then_delete_is_the_withdraw_flow(mirror, tmp_path):
    copy = mirror.export_participant("p_sam", tmp_path / "p_sam-for-participant.sqlite")
    mirror.delete_participant("p_sam")
    assert copy.exists() and not store.participant_path("p_sam", tmp_path / "data").exists()


def test_unknown_participants_are_refused(mirror, tmp_path):
    with pytest.raises(store.UnknownParticipant):
        mirror.export_participant("p_nobody", tmp_path)
    with pytest.raises(ValueError):
        mirror.delete_participant("../escape")                             # ids can't name other files


def test_files_use_wal_and_export_includes_what_is_still_in_the_wal(mirror, tmp_path):
    """PR review (B): WAL + busy timeout, since both sides share the file."""
    held = store.open_participant("p_sam", tmp_path / "data")       # keeps the WAL from being checkpointed
    try:
        assert held.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert held.execute("PRAGMA busy_timeout").fetchone()[0] == 10_000
        with held:
            held.execute("UPDATE participant SET study_arm = 'arm_b'")
        assert store.participant_path("p_sam", tmp_path / "data").with_name("p_sam.sqlite-wal").exists()
        copy = mirror.export_participant("p_sam", tmp_path / "while-open.sqlite")
    finally:
        held.close()
    c = sqlite3.connect(copy)
    try:
        assert c.execute("SELECT study_arm FROM participant").fetchone()[0] == "arm_b"
    finally:
        c.close()
    removed = mirror.delete_participant("p_sam")
    assert not any(p.exists() for p in removed)
