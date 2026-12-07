# 0025 · The participant's copy of their data is a readable file

- **Date:** 2026-12-07
- **Status:** proposed, needs Person A's sign-off
- **Decided by:** B (Lan); the understanding half needs A

## Context
The consent text says "We can give you a copy of your data first, then delete it." `Understanding.export_participant` copies the SQLite file, which a participant can't open or read. The protocol now says the copy is a readable file that the researcher sends privately.

## Decision
On withdrawal (or on request), the researcher's machine writes one self-contained HTML file to `data/exports/`, and the researcher sends it. It holds:
- **interaction side (B):** every conversation with Mirror's replies, settings and their changes, ratings, check-ins sent;
- **understanding side (A):** every belief Mirror held (including retracted and rejected ones) with how sure it was, its basis and its history of changes, the reactions recorded, the facts noted, and the agenda.

Because neither side reads the other's tables (decision 0016), A provides the understanding half as data, and B renders the file. Proposed shape: `Understanding.export_readable(participant_id) -> dict` (outside the contract, like `export_participant`), with plain JSON-able values and no internal ids beyond what's needed to link a reaction to its belief. Nothing is redacted: it is the participant's own data (`docs/schema.md`, export).

The raw SQLite export stays available to the researchers for the study analysis (redacted for `private` items, per the protocol), and is not what the participant receives.

## Why
A readable copy is what "a copy of your data" means to a participant. Rejected: sending the SQLite file (unreadable to most people); B reading A's tables from the exported copy (breaks decision 0016).

## Consequences
- A: `export_readable`, with a test that every table A owns is represented.
- B: `src/study/readable_export.py` renders it with the interaction half; the withdraw flow writes it before deletion.
- Until A adds it, the B half works on its own and the file says that the understanding half is missing, so the withdraw flow is not blocked.
- The file opens with a short plain-language note (`readable_export.BEFORE_YOU_READ`), before anything Mirror believed: these are guesses Mirror made, many of them unsure, most never said to the person, and some may be wrong or uncomfortable to read. Reading every hypothesis at once, including the held ones, is not something the app ever does, so the copy prepares them for it.
- Handing it over (`docs/study-protocol.md` §5): the researcher gives it personally where possible and offers to go through it; it is never sent as a plain email attachment.
- The copy is outside the participant's file, so the registry records that it was made (`export_made_at`), and it is deleted by the retention date with everything else.
