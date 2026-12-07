"""The disclosure hard rules as code (docs/disclosure-policy.md). No LLM. Person B.

Before the director (filter_candidates): HR-6, HR-7, HR-3, HR-4, HR-5, in that order. Turn-wide rules come
first, so a turn where nothing may be raised logs the reason that applies to the whole turn. An item removed
by several rules is logged once, under the first. Facts are filtered by HR-11 only: a private fact is never
offered (decision 0023); other facts are not interpretations, so no other rule applies to them.
For a check-in opener, opener_candidates() applies HR-9's opener rules on top (decision 0022).

After the director (enforce_decision): HR-2 is the schema (raise_items max length 1); HR-8 and the rest are
validate_against_candidates, handled by kind: a bad raise (or a framing the `light` preference forbids) drops the
raise and only then falls back to REFLECT; bad fact ids, a reaction to an item not raised last turn, and agenda
ids that weren't due are dropped one by one without changing the mode. A repair stays a repair.

Check-ins (checkin_status): HR-9.

HR-1 (safety) and HR-10 (held items never reach the voice) live in the turn pipeline and the voice prompt
builder (src/interaction/voice_prompt.py).

Retrieval itself filters nothing for disclosure (docs/schema.md, retrieval), so every rule here runs on the
full list from get_relevant_context.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Sequence
from zoneinfo import ZoneInfo

from src.contract import Confidence, HypothesisItem, ResponseMode, SharedFact
from src.interaction import policy_config as cfg
from src.interaction.director_schema import DirectorDecision, HoldNote, Problem, validate_against_candidates
from src.interaction.store import InteractionState, Preferences

Rule = Literal["HR-3", "HR-4", "HR-5", "HR-6", "HR-7", "HR-9", "HR-11"]


@dataclass(frozen=True)
class Filtered:
    id: str
    rule: Rule

    def as_log(self) -> dict[str, str]:
        return {"id": self.id, "rule": self.rule}


@dataclass(frozen=True)
class FilterResult:
    hypotheses: list[HypothesisItem]               # what the director may consider raising
    facts: list[SharedFact]
    filtered: list[Filtered] = field(default_factory=list)

    @property
    def excluded_ids(self) -> set[str]:
        return {f.id for f in self.filtered}


# --------------------------------------------------------------------------- before the director

def _hr3_recently_rejected(item: HypothesisItem, now: datetime) -> bool:
    """Rejected or deflected within REJECT_COOLDOWN. Measured from when it was raised: RaiseRecord has no
    reaction time, and the reaction comes in the next turn. times_raised already follows the supersede lineage,
    so a reworded idea inherits the rejection."""
    return any(r.reaction is not None and r.reaction.value in cfg.REJECT_COOLDOWN_KINDS
               and now - r.raised_at < cfg.REJECT_COOLDOWN for r in item.times_raised)


def _hr4_raised_recently(item: HypothesisItem, now: datetime) -> bool:
    return any(now - r.raised_at < cfg.RERAISE_COOLDOWN for r in item.times_raised)


def confidence_floor(item: HypothesisItem, prefs: Preferences) -> Confidence:
    """HR-5, plus the `light` preference's floor. SPECULATIVE is never enough."""
    floor = cfg.FLOOR_TENDER if item.sensitivity is not None else cfg.FLOOR_NOT_TENDER
    if prefs.interpretations == "light":
        floor = max(floor, cfg.FLOOR_LIGHT)
    return Confidence(max(int(floor), int(Confidence.TENTATIVE)))


def hr7_blocked(state: InteractionState) -> bool:
    """HR-7: a repair happened within the last REPAIR_BLOCK_USER_TURNS user turns, in any conversation."""
    return state.repair_block_turns_left > 0


def next_repair_block(turns_left: int, mode: ResponseMode, user_turn: bool) -> int:
    """The HR-7 counter to store after a turn. A repair turn starts the block (REPAIR_BLOCK_USER_TURNS);
    each later user turn, in any conversation, uses up one. A turn Mirror starts itself (a check-in opener,
    with no user message) uses up nothing. Call it once per turn, after the director's mode is final."""
    if mode == ResponseMode.REPAIR:
        return cfg.REPAIR_BLOCK_USER_TURNS
    if user_turn and turns_left > 0:
        return turns_left - 1
    return turns_left


def filter_candidates(items: Sequence[HypothesisItem | SharedFact], prefs: Preferences, state: InteractionState,
                      now: datetime) -> FilterResult:
    """Apply HR-3 to HR-7 (hypotheses) and HR-11 (facts) to what get_relevant_context returned.
    `now` comes from src.clock."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware (use src.clock.now())")
    facts = [i for i in items if isinstance(i, SharedFact) and not i.private]
    kept: list[HypothesisItem] = []
    filtered: list[Filtered] = [Filtered(i.id, "HR-11") for i in items if isinstance(i, SharedFact) and i.private]
    turn_rule: Rule | None = None
    if prefs.interpretations == "none":
        turn_rule = "HR-6"
    elif hr7_blocked(state):
        turn_rule = "HR-7"
    for item in items:
        if not isinstance(item, HypothesisItem):
            continue
        rule: Rule | None = turn_rule
        if rule is None and _hr3_recently_rejected(item, now):
            rule = "HR-3"
        if rule is None and _hr4_raised_recently(item, now):
            rule = "HR-4"
        if rule is None and item.confidence < confidence_floor(item, prefs):
            rule = "HR-5"
        if rule is None:
            kept.append(item)
        else:
            filtered.append(Filtered(item.id, rule))
    return FilterResult(kept, facts, filtered)


def opener_candidates(result: FilterResult, agenda_id: str, linked_item_ids: Sequence[str]) -> FilterResult:
    """HR-9's opener rules (decision 0022), applied after filter_candidates for a check-in opener: a hypothesis
    stays a candidate only if it is linked to the agenda item being checked in on and is not tender. Every other
    hypothesis is logged under HR-9. Facts are unchanged."""
    linked = set(linked_item_ids)
    kept, filtered = [], list(result.filtered)
    for h in result.hypotheses:
        if (h.id in linked or agenda_id in h.agenda_ids) and h.sensitivity is None:
            kept.append(h)
        else:
            filtered.append(Filtered(h.id, "HR-9"))
    return FilterResult(kept, result.facts, filtered)


# --------------------------------------------------------------------------- after the director

@dataclass(frozen=True)
class Enforced:
    decision: DirectorDecision                     # what the turn actually uses
    problems: list[str]                            # for director_log.validation_problems, one line per problem
    fallback_applied: bool                         # HR-8: a raise was dropped and the mode fell back to REFLECT


def enforce_decision(decision: DirectorDecision, result: FilterResult, prefs: Preferences,
                     last_raised_item_id: str | None = None, due_agenda_ids: set[str] = frozenset()) -> Enforced:
    """Apply validate_against_candidates and the `light` framing rule, by kind of problem:

    - raise (HR-8, light framing): the raise is dropped and added to `held` with the reason; the mode falls back
      to REFLECT, since a raise is only allowed in offer_hypothesis.
    - fact: the unknown id is removed from facts_to_use. The mode is unchanged.
    - reaction: reaction_to_last_raise is dropped, so no record_response is made for it. Mode unchanged.
    - agenda: the id is removed from agenda_addressed, so mark_agenda_done is never called for it. Mode unchanged.

    `last_raised_item_id` is interaction_state.last_raised.item_id; `due_agenda_ids` are the ids shown to the
    director this turn. Every problem is returned for director_log.validation_problems."""
    problems: list[Problem] = validate_against_candidates(
        decision, hypothesis_ids={h.id for h in result.hypotheses}, fact_ids={f.id for f in result.facts},
        excluded_ids=result.excluded_ids, last_raised_item_id=last_raised_item_id, due_agenda_ids=due_agenda_ids)
    if prefs.interpretations == "light":
        problems += [Problem("raise", r.item_id, f"framing {r.framing} not allowed with interpretations=light ({r.item_id})")
                     for r in decision.raise_items if r.framing not in cfg.LIGHT_FRAMINGS]
    if not problems:
        return Enforced(decision, [], False)
    kinds = {p.kind for p in problems}
    data = decision.model_dump()
    if "fact" in kinds:
        bad = {p.item_id for p in problems if p.kind == "fact"}
        data["facts_to_use"] = [f for f in decision.facts_to_use if f not in bad]
    if "reaction" in kinds:
        data["reaction_to_last_raise"] = None
    if "agenda" in kinds:
        bad = {p.item_id for p in problems if p.kind == "agenda"}
        data["agenda_addressed"] = [a for a in decision.agenda_addressed if a not in bad]
    fallback = "raise" in kinds and bool(decision.raise_items)
    if fallback:
        already_held = {h.item_id for h in decision.held}
        dropped = [HoldNote(item_id=r.item_id, reason="dropped by code: failed validation (HR-8)").model_dump()
                   for r in decision.raise_items if r.item_id not in already_held]
        data["raise_items"] = []
        data["held"] = data["held"] + dropped
        if decision.response_mode == ResponseMode.OFFER_HYPOTHESIS:   # a check-in opener stays a check-in
            data["response_mode"] = ResponseMode.REFLECT
            data["mode_reason"] = f"fallback to reflect: the raise failed validation; director said: {decision.mode_reason}"[:300]
    return Enforced(DirectorDecision.model_validate(data), [str(p) for p in problems], fallback)


# --------------------------------------------------------------------------- check-ins

CheckinStatus = Literal["sent", "skipped_quiet_hours", "skipped_daily_limit", "skipped_disabled",
                        "skipped_recent_safety"]


def in_quiet_hours(local: datetime) -> bool:
    t = local.time()
    if cfg.QUIET_START > cfg.QUIET_END:            # spans midnight, e.g. 22:00-08:00
        return t >= cfg.QUIET_START or t < cfg.QUIET_END
    return cfg.QUIET_START <= t < cfg.QUIET_END


def checkin_status(now: datetime, timezone: str, last_checkin_at: datetime | None, prefs: Preferences,
                   checkins_today: int | None = None, last_safety_at: datetime | None = None) -> CheckinStatus:
    """HR-9 for one due agenda item: "sent" means a check-in may go out now.

    Checked in the participant's own time zone: check-ins off, then a SAFETY turn within SAFETY_CHECKIN_PAUSE
    (decision 0022), then quiet hours, then the daily limit (one per local calendar day). `checkins_today` may be
    passed when the caller counts sent check-ins itself; otherwise `last_checkin_at` on the same local date counts
    as one. Only call this for an item get_due_agenda returned: "only from a due agenda item" is the caller's half
    of HR-9."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware (use src.clock.now())")
    if prefs.checkins == "off":
        return "skipped_disabled"
    if last_safety_at is not None and now - last_safety_at < cfg.SAFETY_CHECKIN_PAUSE:
        return "skipped_recent_safety"
    zone = ZoneInfo(timezone)
    local = now.astimezone(zone)
    if in_quiet_hours(local):
        return "skipped_quiet_hours"
    if checkins_today is None:
        checkins_today = int(last_checkin_at is not None and last_checkin_at.astimezone(zone).date() == local.date())
    if checkins_today >= cfg.MAX_CHECKINS_PER_DAY:
        return "skipped_daily_limit"
    return "sent"

