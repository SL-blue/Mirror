"""src/study/registry.py: the study registry lives outside every participant file and survives deletion."""

import sqlite3

import pytest

from src import clock
from src.study import registry
from src.understanding import store as participant_files
from src.understanding.service import Understanding


@pytest.fixture
def reg(tmp_path, frozen):
    conn = registry.open_registry(tmp_path / "registry.sqlite")
    yield conn
    conn.close()


def test_path_comes_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("MIRROR_REGISTRY_PATH", str(tmp_path / "r.sqlite"))
    assert registry.registry_path() == tmp_path / "r.sqlite"


def test_consent_then_withdrawal_then_deletion(reg):
    row = registry.record_consent(reg, "p_lin", "consent-v0")
    assert row.consented_at == clock.now() and row.withdrawn_at is None
    clock.advance(days=3)
    assert registry.record_withdrawal(reg, "p_lin").withdrawn_at == clock.now()
    clock.advance(minutes=1)
    done = registry.record_deletion(reg, "p_lin")
    assert done.data_deleted_at == clock.now() and done.withdrawn_at < done.data_deleted_at
    clock.advance(minutes=1)
    assert registry.record_deletion(reg, "p_lin") == done           # idempotent: keeps the first time


def test_order_is_enforced(reg):
    with pytest.raises(registry.RegistryError):
        registry.record_withdrawal(reg, "p_none")
    registry.record_consent(reg, "p_lin", "consent-v0")
    with pytest.raises(registry.RegistryError):
        registry.record_deletion(reg, "p_lin")                       # not withdrawn yet
    with pytest.raises(registry.RegistryError):
        registry.record_consent(reg, "p_lin", "consent-v1")          # already registered


def test_rows_are_never_deleted(reg):
    registry.record_consent(reg, "p_lin", "consent-v0")
    with pytest.raises(sqlite3.IntegrityError):
        reg.execute("DELETE FROM registry")


def test_the_record_survives_deleting_the_participant_file(tmp_path, reg):
    """The end-to-end order from docs/schema.md (withdraw flow), without the UI."""
    data = tmp_path / "participants"
    path = participant_files.create_participant("p_lin", "America/New_York", data)
    registry.record_consent(reg, "p_lin", "consent-v0")
    registry.record_withdrawal(reg, "p_lin")
    Understanding(data).delete_participant("p_lin")
    assert not path.exists()
    registry.record_deletion(reg, "p_lin")
    assert registry.get(reg, "p_lin").data_deleted_at is not None
    assert not (data / "registry.sqlite").exists()                  # not inside the participant folder
