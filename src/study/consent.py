"""The consent gate (docs/study-protocol.md §3, decision 0024). Person B.

The text below is the protocol's consent text, word for word; tests/study/test_consent.py fails if they drift
apart. Change the protocol first, then this copy, and bump CONSENT_VERSION if the meaning changes.

Consent is recorded twice: in the study registry first (the ethics record, which outlives the participant's
file), then in the `consent` table in the participant's file (what the app's gate reads). Accepting again with
the same version is a no-op, so a retry after a half-finished accept completes it.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from src import clock, db, settings
from src.study import registry

CONSENT_VERSION = "consent v1"
DELETION_DATE = "7 January 2027"   # in the text below; the readable copy repeats it

CONSENT_TEXT = """\
**Trying out Mirror for a week**

Mirror is a prototype AI companion built by two students for a course project. It helps with motivation and everyday life by noticing patterns in what you tell it, and deciding when, and whether, to mention them.

**What happens.** For one week you chat with Mirror whenever you like, ideally once or twice a day. Mirror may sometimes send you a short check-in. Now and then it asks you to rate a reply. Halfway through we have a short chat with you, and at the end we talk for about 40 minutes about how it went, including showing you what Mirror came to believe about you.

**Mirror forms interpretations about you.** That is what we're studying. They may be wrong. You can see some of them in the app ("What Mirror thinks") and mark any as wrong. In the final conversation we show you all of them.

**Mirror is not therapy.** It can't help in a crisis. If you're struggling or thinking about harming yourself, please contact the services listed in the app, or emergency services.

**What we store.** Your messages, Mirror's replies, what Mirror believes about you, the facts it noted, your ratings and settings, and records of how Mirror made each decision. It is kept in one file on the team's computer, never in our code repository. Only the two of us can see it.

**Who else processes it.** To reply, Mirror sends your messages to Anthropic's Claude API, which processes them under its API terms. Please don't share anything you wouldn't want processed by an outside service, such as other people's private details or identifying information.

**How we use it.** For our course report. With your permission (asked separately at the end), we may quote short excerpts, without your name or anything that identifies you.

**You can stop at any time,** without giving a reason, from Settings or by telling us. We can give you a copy of your data first, then delete it. Deletion is permanent.

**When it's deleted anyway.** All data from the week is deleted by **7 January 2027**, after the report is graded.

Questions: **sun.lan1@northeastern.edu**.

☐ I'm 18 or older, I've read this, and I agree to take part."""

_BOLD = re.compile(r"\*\*(.+?)\*\*")


class ConsentError(ValueError):
    """The consent can't be accepted (wrong version, or the participant has withdrawn)."""


class DraftConsent(RuntimeError):
    """The consent text still has a REVIEW placeholder; set MIRROR_ALLOW_DRAFT_CONSENT=1 for the team's own use."""


def _segments(paragraph: str) -> list[dict]:
    out, pos = [], 0
    for m in _BOLD.finditer(paragraph):
        if m.start() > pos:
            out.append({"text": paragraph[pos:m.start()], "bold": False})
        out.append({"text": m.group(1), "bold": True})
        pos = m.end()
    if pos < len(paragraph):
        out.append({"text": paragraph[pos:], "bold": False})
    return out


def document(text: str | None = None) -> dict:
    """The consent text as {version, title, paragraphs (lists of {text, bold} segments), agreement}, for the page.
    Refuses text with a REVIEW placeholder unless MIRROR_ALLOW_DRAFT_CONSENT=1."""
    text = CONSENT_TEXT if text is None else text
    if "REVIEW" in text and settings.get("MIRROR_ALLOW_DRAFT_CONSENT") != "1":
        raise DraftConsent("the consent text still contains a REVIEW placeholder")
    blocks = [b.strip() for b in text.split("\n\n") if b.strip()]
    title = _BOLD.fullmatch(blocks[0]).group(1)
    agreement = blocks[-1].removeprefix("☐").strip()
    return {"version": CONSENT_VERSION, "title": title,
            "paragraphs": [_segments(b) for b in blocks[1:-1]], "agreement": agreement}


def is_active(conn: sqlite3.Connection, participant_id: str) -> bool:
    """Has this participant accepted the current consent version, and not withdrawn? (The gate.)"""
    row = conn.execute("SELECT consent_version, withdrawn_at FROM consent WHERE participant_id = ?",
                       (participant_id,)).fetchone()
    return row is not None and row["consent_version"] == CONSENT_VERSION and row["withdrawn_at"] is None


def accept(conn: sqlite3.Connection, participant_id: str, version: str,
           registry_path: str | Path | None = None) -> None:
    """Record consent: the registry first, then the participant's file. Idempotent for the same version."""
    if version != CONSENT_VERSION:
        raise ConsentError(f"this page showed {version!r}; the current text is {CONSENT_VERSION!r}: reload it")
    reg = registry.open_registry(registry_path)
    try:
        row = registry.get(reg, participant_id)
        if row is None:
            registry.record_consent(reg, participant_id, version)
        elif row.withdrawn_at is not None:
            raise ConsentError(f"{participant_id} has withdrawn")
        elif row.consent_version != version:
            raise ConsentError(f"{participant_id} consented to {row.consent_version!r}; re-consent isn't supported")
    finally:
        reg.close()
    with db.write_transaction(conn):
        existing = conn.execute("SELECT consent_version, withdrawn_at FROM consent WHERE participant_id = ?",
                                (participant_id,)).fetchone()
        if existing is None:
            conn.execute("INSERT INTO consent (participant_id, consent_version, accepted_at) VALUES (?, ?, ?)",
                         (participant_id, version, db.to_db_time(clock.now())))
        elif existing["withdrawn_at"] is not None or existing["consent_version"] != version:
            raise ConsentError(f"{participant_id}: the stored consent doesn't match; ask a researcher")
