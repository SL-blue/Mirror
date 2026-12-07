"""src/study/consent.py: the consent text and the gate (docs/study-protocol.md §3, decision 0024)."""

from pathlib import Path

import pytest

from src.interaction import store
from src.study import consent, registry
from src.understanding import store as participant_files

PROTOCOL = Path(__file__).resolve().parents[2] / "docs" / "study-protocol.md"


def protocol_consent_text() -> str:
    section = PROTOCOL.read_text(encoding="utf-8").split("## 3. Consent", 1)[1].split("\n## 4.", 1)[0]
    quoted = [line for line in section.splitlines() if line.startswith(">")]
    return "\n".join(line[2:] if line.startswith("> ") else line[1:] for line in quoted)


def test_the_app_shows_the_protocols_text_word_for_word():
    assert consent.CONSENT_TEXT == protocol_consent_text()
    assert f"**{consent.CONSENT_VERSION}**" in PROTOCOL.read_text(encoding="utf-8")


def test_the_text_has_no_review_placeholder_left():
    assert "REVIEW" not in consent.CONSENT_TEXT
    assert f"**{consent.DELETION_DATE}**" in consent.CONSENT_TEXT
    consent.document()                                            # doesn't raise


def test_the_document_structure():
    doc = consent.document()
    assert doc["title"] == "Trying out Mirror for a week"
    assert doc["agreement"] == "I'm 18 or older, I've read this, and I agree to take part."
    assert doc["paragraphs"][2][0] == {"text": "Mirror forms interpretations about you.", "bold": True}
    assert all(s["text"] and "**" not in s["text"] for p in doc["paragraphs"] for s in p)


def test_a_review_placeholder_is_refused_unless_allowed(monkeypatch):
    draft = consent.CONSENT_TEXT.replace("7 January 2027", "REVIEW: date")
    monkeypatch.delenv("MIRROR_ALLOW_DRAFT_CONSENT", raising=False)
    with pytest.raises(consent.DraftConsent):
        consent.document(draft)
    monkeypatch.setenv("MIRROR_ALLOW_DRAFT_CONSENT", "1")
    assert consent.document(draft)["version"] == consent.CONSENT_VERSION


@pytest.fixture
def setup(tmp_path, frozen):
    participant_files.create_participant("p_lin", "America/New_York", tmp_path)
    conn = store.open_participant("p_lin", tmp_path)
    yield conn, tmp_path / "registry.sqlite"
    conn.close()


def test_accept_writes_the_registry_then_the_file_and_is_idempotent(setup):
    conn, reg_path = setup
    assert not consent.is_active(conn, "p_lin")
    consent.accept(conn, "p_lin", consent.CONSENT_VERSION, reg_path)
    consent.accept(conn, "p_lin", consent.CONSENT_VERSION, reg_path)
    assert consent.is_active(conn, "p_lin")
    reg = registry.open_registry(reg_path)
    try:
        assert registry.get(reg, "p_lin").consent_version == consent.CONSENT_VERSION
    finally:
        reg.close()


def test_a_half_finished_accept_is_completed_by_a_retry(setup):
    conn, reg_path = setup
    reg = registry.open_registry(reg_path)
    registry.record_consent(reg, "p_lin", consent.CONSENT_VERSION)   # the registry write happened, the file's didn't
    reg.close()
    assert not consent.is_active(conn, "p_lin")
    consent.accept(conn, "p_lin", consent.CONSENT_VERSION, reg_path)
    assert consent.is_active(conn, "p_lin")


def test_a_wrong_version_or_a_withdrawal_is_refused(setup):
    conn, reg_path = setup
    with pytest.raises(consent.ConsentError):
        consent.accept(conn, "p_lin", "consent v0", reg_path)
    consent.accept(conn, "p_lin", consent.CONSENT_VERSION, reg_path)
    reg = registry.open_registry(reg_path)
    registry.record_withdrawal(reg, "p_lin")
    reg.close()
    with pytest.raises(consent.ConsentError):
        consent.accept(conn, "p_lin", consent.CONSENT_VERSION, reg_path)


def test_a_withdrawn_or_old_consent_row_is_not_active(setup):
    conn, _ = setup
    conn.execute("INSERT INTO consent (participant_id, consent_version, accepted_at) VALUES "
                 "('p_lin', 'consent v0', '2026-12-01T09:00:00+00:00')")
    assert not consent.is_active(conn, "p_lin")
    conn.execute("UPDATE consent SET consent_version = ?, withdrawn_at = '2026-12-02T09:00:00+00:00'",
                 (consent.CONSENT_VERSION,))
    assert not consent.is_active(conn, "p_lin")
