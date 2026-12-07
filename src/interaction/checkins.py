"""Check-ins: Mirror's one proactive behavior (CLAUDE.md section 6, item 5). Person B.

run_due_checkins(now, deps) is called every 15 minutes by the scheduler (src/interaction/scheduler.py) with
src.clock.now(), and directly by tests, evals and the persona simulation with a simulated time. For each
participant (decision 0022):

  1. skip this run if a turn for the participant is running (the shared turn lock);
  2. wait, logging nothing, if they sent a message in the last USER_ACTIVE_WINDOW (the live director already
     sees the due item);
  3. get_due_agenda(now), then HR-9 for each due item in the participant's time zone: check-ins off, a SAFETY turn
     in the last SAFETY_CHECKIN_PAUSE, quiet hours, one a day. The first item allowed is sent; every other one is
     skipped. A skip is logged once per item, status and local day;
  4. the opener: the hard rules (HR-3 to HR-7, HR-11), then HR-9's opener rules (only a linked, non-tender belief
     may be raised), the director (mode check_in), the voice (no history, no recall), HR-10 on the built prompt;
  5. one transaction: the conversation_turn row (user_text NULL, initiated_by mirror), one director_log row, the
     sent checkin row, last_checkin_at (and last_raised if it raised something);
  6. in the background: record_observation (initiated_by "mirror"), then mark_agenda_done for the item.

If the director or the voice fails, or the prompt leaks after the rebuild, nothing is sent and nothing is logged in
`checkin`: the next run tries again. Talks to the understanding side only through UnderstandingAPI.
"""

from __future__ import annotations

import logging
import re
import time as _time
import uuid
from dataclasses import dataclass
from datetime import datetime, time
from pathlib import Path
from typing import Iterable, Literal, Sequence
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from src.contract import AgendaItem, ConversationState, Episode, HypothesisItem, ResponseMode
from src.interaction import director_prompt, store
from src.interaction import policy_config as cfg
from src.interaction.director_schema import DirectorDecision, HoldNote, RaiseInstruction
from src.interaction.hard_rules import (FilterResult, checkin_status, enforce_decision, filter_candidates,
                                        opener_candidates)
from src.interaction.store import DirectorLogRow, LastRaised, SentCheckin, TurnRow
from src.interaction.turn import TurnDeps, new_conversation_id, turn_lock
from src.study import ratings
from src.interaction.voice_prompt import PROMPT_NAME as VOICE, build_voice_variables, find_hr10_leaks
from src.llm import LLMError, load_prompt
from src.understanding import store as participant_files   # file paths only; no understanding table is read

log = logging.getLogger(__name__)

PARTICIPANT_FILE = re.compile(r"^(p_[A-Za-z0-9_-]{1,64})\.sqlite$")
# What the director sees in place of a user message, and what retrieval is asked about.
DIRECTOR_MESSAGE = "(none: Mirror is starting this conversation as a check-in about the due agenda item below)"
CONTEXT_MESSAGE = "(Mirror is starting a check-in: {description})"

Status = Literal["sent", "skipped_quiet_hours", "skipped_daily_limit", "skipped_disabled", "skipped_recent_safety",
                 "deferred_user_active", "busy", "failed"]


@dataclass(frozen=True)
class CheckinOutcome:
    """What one run decided for one participant and agenda item. `logged` says whether a checkin row was written
    (a sent row always is; a skip only the first time that day; deferred, busy and failed never are)."""
    participant_id: str
    agenda_id: str | None
    status: Status
    logged: bool = False
    conversation_id: str | None = None
    raised_item_id: str | None = None


def participant_ids(data_dir: str | Path | None = None, registry_path: str | Path | None = None,
                    require_consent: bool = False) -> list[str]:
    """Every participant file in the data folder, minus anyone the study registry lists as withdrawn. With
    `require_consent` (the app: decision 0024), also minus anyone whose file has no active consent, so nobody is
    written to before they agreed or after they withdrew. Tests and the simulation leave it off."""
    folder = participant_files.data_dir(data_dir)
    ids = sorted(m.group(1) for p in folder.glob("p_*.sqlite") if (m := PARTICIPANT_FILE.match(p.name)))
    from src.study import consent, registry
    path = registry.registry_path(registry_path)
    if ids and path.exists():
        conn = registry.open_registry(path)
        try:
            ids = [pid for pid in ids if not ((row := registry.get(conn, pid)) and row.withdrawn_at)]
        finally:
            conn.close()
    if require_consent:
        ids = [pid for pid in ids if _has_consent(pid, data_dir, consent)]
    return ids


def _has_consent(pid: str, data_dir: str | Path | None, consent) -> bool:
    try:
        conn = store.open_participant(pid, data_dir)
    except LookupError:
        return False                    # deleted since the folder was listed
    try:
        return consent.is_active(conn, pid)
    finally:
        conn.close()


def deps_participant_ids(deps: TurnDeps) -> list[str]:
    """participant_ids() with the settings in deps: what the scheduler works through."""
    return participant_ids(deps.data_dir, deps.registry_path, deps.require_consent)


def run_due_checkins(now: datetime, deps: TurnDeps, participants: Iterable[str] | None = None
                     ) -> list[CheckinOutcome]:
    """One scheduler run. `now` comes from src.clock. A failure for one participant is logged and never stops the
    others."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware (use src.clock.now())")
    outcomes: list[CheckinOutcome] = []
    for pid in (deps_participant_ids(deps) if participants is None else participants):
        try:
            outcomes += _for_participant(pid, now, deps)
        except Exception:
            log.exception("check-ins for %s failed", pid)
            outcomes.append(CheckinOutcome(pid, None, "failed"))
    return outcomes


def _local_midnight(now: datetime, zone: ZoneInfo) -> datetime:
    return datetime.combine(now.astimezone(zone).date(), time(0), tzinfo=zone)


def _for_participant(pid: str, now: datetime, deps: TurnDeps) -> list[CheckinOutcome]:
    lock = turn_lock(pid)
    if not lock.acquire(blocking=False):
        return [CheckinOutcome(pid, None, "busy")]
    try:
        conn = store.open_participant(pid, deps.data_dir)
        try:
            last_user = store.last_turn_at(conn, initiated_by="user")
            if last_user is not None and now - last_user < cfg.USER_ACTIVE_WINDOW:
                return [CheckinOutcome(pid, None, "deferred_user_active")]
            due = deps.understanding.get_due_agenda(pid, now)
            if not due:
                return []
            prefs = store.get_preferences(conn, pid)
            tz = store.participant_timezone(conn)
            midnight = _local_midnight(now, ZoneInfo(tz))
            sent_today = store.sent_checkins_since(conn, midnight)
            last_safety = store.last_crisis_turn_at(conn)      # fail-closed turns don't pause (0009)
            out: list[CheckinOutcome] = []
            for item in due:
                status = checkin_status(now, tz, None, prefs, checkins_today=sent_today, last_safety_at=last_safety)
                if status != "sent":
                    logged = store.log_checkin_skip(conn, pid, item.id, item.due_at, status, midnight, at=now)
                    out.append(CheckinOutcome(pid, item.id, status, logged))
                    continue
                sent = _Opener(conn, pid, item, now, prefs, tz, deps).send()
                if sent is None:
                    out.append(CheckinOutcome(pid, item.id, "failed"))
                    break                       # the next run tries again; don't pile up failures this run
                out.append(sent)
                sent_today += 1
            return out
        finally:
            conn.close()
    finally:
        lock.release()


class _Opener:
    """One check-in opener. send() returns the outcome, or None if nothing could be sent."""

    def __init__(self, conn, pid: str, item: AgendaItem, now: datetime, prefs: store.Preferences, tz: str,
                 deps: TurnDeps):
        self.conn, self.pid, self.item, self.now, self.prefs, self.tz, self.deps = conn, pid, item, now, prefs, tz, deps
        self.problems: list[str] = []
        self.models: dict[str, str] = {}

    def send(self) -> CheckinOutcome | None:
        cid = new_conversation_id()
        episode_id = f"ep_{uuid.uuid4().hex[:16]}"
        state = store.get_state(self.conn, self.pid)
        ctx = self.deps.understanding.get_relevant_context(ConversationState(
            participant_id=self.pid, conversation_id=cid,
            current_message=CONTEXT_MESSAGE.format(description=self.item.description), now=self.now))
        context_hyps = [i for i in ctx.items if isinstance(i, HypothesisItem)]
        result = opener_candidates(filter_candidates(ctx.items, self.prefs, state, self.now),
                                   self.item.id, self.item.linked_item_ids)

        # the director
        variables = director_prompt.build_director_variables(
            self.prefs, [], DIRECTOR_MESSAGE, None, result.hypotheses, result.facts, [self.item], self.now, self.tz)
        started = _time.monotonic()
        try:
            out = self.deps.director_llm.complete(director_prompt.PROMPT_NAME, variables, DirectorDecision)
        except (LLMError, ValidationError) as e:
            log.error("check-in director failed for %s: %s", self.pid, type(e).__name__)
            return None
        self.models["director"] = out.model
        latency_director = int((_time.monotonic() - started) * 1000)
        enforced = enforce_decision(out.output, result, self.prefs, None, {self.item.id})
        self.problems += enforced.problems
        decision = self._opener_checks(enforced.decision)
        if decision is None:
            return None
        raise_ = None
        if decision.raise_items:
            instr = decision.raise_items[0]
            raise_ = (instr, next(h for h in result.hypotheses if h.id == instr.item_id))
        facts = [f for f in result.facts if f.id in decision.facts_to_use]

        # the voice
        started = _time.monotonic()
        voiced = self._voice(raise_, facts, context_hyps)
        if voiced is None:
            return None
        text, raise_, voice_version = voiced
        latency_voice = int((_time.monotonic() - started) * 1000)
        if raise_ is None and decision.raise_items:            # dropped by the HR-10 rebuild
            decision = _drop_raise(decision, "dropped by code: HR-10 rebuild")
        raised_id = raise_[0].item_id if raise_ is not None else None

        # store: conversation_turn, director_log, checkin, interaction_state
        turn = TurnRow(cid, 0, episode_id, None, text, ResponseMode.CHECK_IN.value, "mirror", self.now)
        log_row = DirectorLogRow(
            participant_id=self.pid, episode_id=episode_id, turn_index=0, safety_step0=False,
            candidates_before=[h.id for h in context_hyps] + [f.id for f in ctx.items if not isinstance(f, HypothesisItem)],
            filtered=[f.as_log() for f in result.filtered],
            candidates_after=[h.id for h in result.hypotheses] + [f.id for f in result.facts],
            decision=decision.model_dump(mode="json"), validation_problems=self.problems,
            fallback_applied=enforced.fallback_applied, director_prompt_version=out.prompt_version,
            voice_prompt_version=voice_version, models=self.models,
            latency_ms_director=latency_director, latency_ms_voice=latency_voice,
            rating_asked=ratings.should_ask(ResponseMode.CHECK_IN, raised_id, self.deps.rng))
        changes = {"last_checkin_at": self.now}
        if raised_id:
            changes["last_raised"] = LastRaised(raised_id, episode_id, 0)
        store.commit_turn(self.conn, self.pid, turn, log_row, checkin=SentCheckin(self.item.id, self.item.due_at),
                          **changes)

        # the episode, then the agenda item, in the background
        self.deps.background.submit(self.deps.understanding.record_observation, Episode(
            id=episode_id, participant_id=self.pid, conversation_id=cid, turn_index=0, user_text="",
            assistant_text=text, response_mode=ResponseMode.CHECK_IN,
            surfaced_item_ids=[raised_id] if raised_id else [], initiated_by="mirror", at=self.now), key=self.pid)
        self.deps.background.submit(self.deps.understanding.mark_agenda_done, self.pid, self.item.id, key=self.pid)
        return CheckinOutcome(self.pid, self.item.id, "sent", True, cid, raised_id)

    def _opener_checks(self, decision: DirectorDecision) -> DirectorDecision | None:
        """What an opener must be, whatever the director said: mode check_in, this agenda item addressed, no
        reaction, no recall. A safety concern sends nothing (there is no message to answer)."""
        if decision.safety_concern:
            log.warning("check-in director flagged a safety concern for %s; nothing sent", self.pid)
            return None
        fixes = {}
        if decision.response_mode != ResponseMode.CHECK_IN:
            self.problems.append(f"mode {decision.response_mode.value} in a check-in opener; used check_in")
            fixes["response_mode"] = ResponseMode.CHECK_IN
        if decision.agenda_addressed != [self.item.id]:
            fixes["agenda_addressed"] = [self.item.id]
        if decision.reaction_to_last_raise is not None:
            self.problems.append("reaction_to_last_raise in a check-in opener; dropped")
            fixes["reaction_to_last_raise"] = None
        if decision.use_recall:
            self.problems.append("use_recall in a check-in opener; dropped")
            fixes["use_recall"] = False
        if not fixes:
            return decision
        return DirectorDecision.model_validate({**decision.model_dump(), **fixes})

    def _voice(self, raise_: tuple[RaiseInstruction, HypothesisItem] | None, facts, context_hyps
               ) -> tuple[str, tuple | None, str] | None:
        """HR-10 on the built prompt (one rebuild with no raise and no facts), then the voice with no history and
        no tools. None if nothing can be sent."""
        prompt = load_prompt(VOICE)
        variables = None
        for attempt in (1, 2):
            raised_id = raise_[0].item_id if raise_ is not None else None
            held = [h for h in context_hyps if h.id != raised_id]
            variables = build_voice_variables(ResponseMode.CHECK_IN, self.prefs, None, facts, raise_,
                                              checkin_description=self.item.description)
            leaks = find_hr10_leaks(*prompt.render(variables), held)
            if not leaks:
                break
            log.error("HR-10 leak in a check-in opener for %s: %s", self.pid, leaks)
            self.problems += [f"HR-10: {p}" for p in leaks]
            if attempt == 2:
                return None
            raise_, facts = None, []
        try:
            out = self.deps.voice_llm.converse(VOICE, variables, [], None, None)
        except LLMError as e:
            log.error("check-in voice failed for %s: %s", self.pid, type(e).__name__)
            return None
        self.models["voice"] = out.model
        return out.text, raise_, out.prompt_version


def _drop_raise(decision: DirectorDecision, reason: str) -> DirectorDecision:
    data = decision.model_dump()
    data["held"] += [HoldNote(item_id=r.item_id, reason=reason).model_dump() for r in decision.raise_items]
    data["raise_items"] = []
    return DirectorDecision.model_validate(data)


def pending(conn, now: datetime) -> Sequence[store.PendingCheckin]:
    """Check-ins the page lists as waiting: sent within PENDING_CHECKIN_WINDOW and not answered yet."""
    return store.pending_checkins(conn, now - cfg.PENDING_CHECKIN_WINDOW)
