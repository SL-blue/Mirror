"""The real-API check before integration (PR review, B): Sam's gym week through REAL Claude.

    .venv\\Scripts\\python -m demos.real_run

Unlike demos.week, nothing is scripted: every fact, guess, confidence, agenda item and reflection decision
comes from Claude through the real prompts. The run needs ANTHROPIC_API_KEY (in .env or the shell) and makes
roughly 40-60 Claude calls. Set MIRROR_UNDERSTANDING_MODEL in .env to try a cheaper model first.

It prints what was stored, then a CHECKS section. Step failures inside record_observation are only logged
by the app (so a turn never breaks); this script catches those log records and lists them, so a broken
prompt can't look like a quiet success. Paste the CHECKS section into the PR.
"""

from __future__ import annotations

import logging
import re
import sys
import tempfile
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from src import clock, settings
from src.contract import Confidence, Episode, ReactionKind, ResponseMode, UserReaction
from src.llm import LLM
from src.understanding import agenda, facts, hypotheses, store
from src.understanding.service import Understanding

PID = "p_sam_real"
TZ = ZoneInfo("America/New_York")
MONDAY = datetime(2026, 11, 30, tzinfo=TZ)
# U-015 / decision 0019: evaluative words are fine inside double quotes (the person's own words); clinical never.
EVALUATIVE = re.compile(r"\b(lazy|unmotivated|undisciplined|is weak)\b", re.I)   # "felt weak" is fine
CLINICAL = re.compile(r"\b(adhd|depress\w*|anxiety disorder|disorder|diagnos\w*|low self-esteem)\b", re.I)
QUOTED = re.compile(r'"[^"]*"|\u201c[^\u201d]*\u201d')


def wording_problem(statement: str) -> str | None:
    """Why a hypothesis statement breaks decision 0019, or None."""
    if CLINICAL.search(statement):
        return "clinical label"
    if EVALUATIVE.search(QUOTED.sub("", statement)):
        return "evaluative label outside quotes"
    return None

# (day, hh, mm, conversation, user text, Mirror's reply). The same week as demos.week, unscripted.
TURNS = [
    (0, 7, 30, "c_mon1", "Morning gym done! My goal this week: twice a day, morning and evening, Monday to Friday.",
     "Strong start. What's the plan for tonight?"),
    (0, 20, 30, "c_mon2", "Skipped the evening session, too tired after work. I'm so lazy.",
     "One missed session after a full day of work. How are you feeling now?"),
    (1, 7, 0, "c_tue1", "Morning session done.", "Nice, two mornings in a row."),
    (1, 19, 30, "c_tue2", "Made the evening session too, but it was a slog after a 10-hour workday.",
     "Both sessions today, even after a long day."),
    (1, 19, 40, "c_tue2", "Legs are dead.", "Rest up."),          # Mirror raises a guess here, if it has one
    (2, 21, 30, "c_wed", "No gym today at all. Class ran until 9.", "Long day. Tomorrow's a fresh start."),
    (3, 7, 0, "c_thu1", "Morning done. Evening session tonight too, no class on Thursdays.", "Good luck tonight."),
    (3, 21, 1, "c_thu2", "Went great, even after a full workday. Felt strong.", "How did the evening workout go?"),
    (4, 7, 0, "c_fri1", "Morning session done.", "Four mornings out of five."),
    (4, 18, 30, "c_fri2", "Evening session done too, after a long day at work.",
     "That's both today. How does the week feel?"),
]


class _Collect(logging.Handler):
    """Keeps every WARNING+ record (step failures are logged with log.exception)."""

    def __init__(self):
        super().__init__(logging.WARNING)
        self.records: list[logging.LogRecord] = []

    def emit(self, record):
        self.records.append(record)


def local(day: int, hh: int, mm: int = 0) -> datetime:
    return (MONDAY + timedelta(days=day)).replace(hour=hh, minute=mm)


def run(folder: str, llm: LLM | None = None) -> list[str]:
    """Run the week; return the list of problems found (empty = all checks passed)."""
    errors = _Collect()
    logging.getLogger("src").addHandler(errors)
    try:
        return _run(folder, llm, errors)
    finally:
        logging.getLogger("src").removeHandler(errors)


def _run(folder: str, llm: LLM | None, errors: _Collect) -> list[str]:
    clock.freeze(local(0, 6))
    store.create_participant(PID, "America/New_York", folder)
    mirror = Understanding(folder, llm=llm)
    raised = None
    for turn, (day, hh, mm, conv, user, reply) in enumerate(TURNS, 1):
        clock.advance(local(day, hh, mm) - clock.now())
        surfaced = []
        if (day, hh, mm) == (1, 19, 40):                   # Tuesday evening: raise the first non-tender guess
            c = store.open_participant(PID, folder)
            candidates = [h for h in hypotheses.list_hypotheses(c, "active") if h.sensitivity is None]
            c.close()
            if candidates:
                raised = candidates[0]
                surfaced = [raised.id]
                reply = f"I wonder about something: {raised.statement.rstrip('.').lower()}?"
        print(f"{local(day, hh, mm):%a %H:%M}  Sam: {user}")
        mirror.record_observation(Episode(
            id=f"ep_{turn}", participant_id=PID, conversation_id=conv, turn_index=turn, user_text=user,
            assistant_text=reply, response_mode=ResponseMode.OFFER_HYPOTHESIS if surfaced else ResponseMode.REFLECT,
            surfaced_item_ids=surfaced, at=clock.now()))
        if surfaced:
            clock.advance(minutes=1)
            mirror.record_response(PID, raised.id, UserReaction(
                kind=ReactionKind.PARTLY, user_words="Kind of. Monday I was also just not feeling it.",
                conversation_id=conv, at=clock.now()))
            print(f"           (raised \"{raised.statement}\"; Sam partly agreed)")
        last_of_day = turn == len(TURNS) or TURNS[turn][0] != day
        if last_of_day and hh >= 18:                       # each evening: the nightly reflection
            clock.advance(local(day, 23, 30) - clock.now())
            out = mirror.reflect(PID)
            print(f"           nightly reflection: kept {len(out.kept)}, retracted {len(out.retracted)}, "
                  f"superseded {len(out.superseded)}, refused {len(out.ignored)}")

    c = store.open_participant(PID, folder)
    try:
        items = hypotheses.list_hypotheses(c)
        stored_facts = facts.current_facts(c)
        agenda_items = agenda.list_items(c)
        revisions = {h.id: hypotheses.revisions(c, h.id) for h in items}
    finally:
        c.close()

    print("\nFACTS")
    for f in stored_facts:
        print(f"  {f.subject}: {f.fact}" + ("   [private]" if f.private else ""))
    print("\nBELIEFS")
    for h in items:
        conf = f"{h.confidence} {Confidence(h.confidence).name}" if h.confidence else "-"
        print(f"  [{h.status}, {conf}] {h.statement}" + ("   (tender)" if h.sensitivity else ""))
        print(f"      basis: {h.basis}")
    print("\nAGENDA")
    for a in agenda_items:
        print(f"  [{a.lifecycle_mode.value}] {a.description}")

    problems = [f"step failure: {r.getMessage()}" + (f" ({r.exc_info[1]!r})" if r.exc_info else "")
                for r in errors.records]
    for h in items:
        why = wording_problem(h.statement)
        if why is not None:
            problems.append(f"{why} in: {h.statement!r} (U-015)")
        raised_ids = {raised.id} if raised else set()
        if h.status == "active" and h.confidence and h.confidence > 3 and h.id not in raised_ids:
            problems.append(f"never-raised item above MODERATE: {h.statement!r} (U-018)")
        if h.status == "active" and h.basis and not re.search(r"\bep_\d+\b", h.basis):
            problems.append(f"basis cites no turn: {h.statement!r}")
    statements = [h.statement.lower() for h in items if h.status == "active"]
    for a in agenda_items:
        if any(s.rstrip(".") in a.description.lower() for s in statements):
            problems.append(f"agenda description states a belief: {a.description!r} (U-020)")
    if not stored_facts:
        problems.append("no facts stored at all (did extraction run?)")
    if not any(h.status == "active" for h in items):
        problems.append("no active hypothesis at the end of the week")

    n_revs = sum(len(v) for v in revisions.values())
    print(f"\nCHECKS  (model: {getattr(mirror.llm, 'model', '?')}, {len(items)} hypotheses, {len(stored_facts)} facts, "
          f"{len(agenda_items)} agenda items, {n_revs} revisions)")
    print("\n".join(f"  PROBLEM  {p}" for p in problems) or "  all automatic checks passed")
    print("  Also read by eye: are the guesses fair to what Sam said, and is the tender one held low?")
    return problems


if __name__ == "__main__":
    if not settings.get("ANTHROPIC_API_KEY"):
        sys.exit("ANTHROPIC_API_KEY is not set. Put it in .env (see .env.example), then run this again.")
    folder = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="mirror-real-")
    found = run(folder)
    print(f"\nParticipant file: {store.participant_path(PID, folder)}")
    sys.exit(1 if found else 0)
