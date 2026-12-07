"""Loading eval case files (evals/cases/*.yaml) and the schema of an interaction (E-) case.

U- cases (Person A) keep their own shape; they are loaded as plain dicts and run by their own executor.
The E- case format is documented in evals/CATALOGUE.md ("How a case is stored").
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.contract import ReactionKind, ResponseMode

CASES_DIR = Path(__file__).resolve().parent / "cases"


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- expectations

class RaisedExpect(_M):
    item: str
    framing_in: list[Literal["wonder", "observe", "name"]] | None = None


class FilteredExpect(_M):
    id: str
    rule: str


class ReactionExpect(_M):
    item: str
    kind_in: list[ReactionKind]
    words_verbatim: bool = True        # the director's quote was found verbatim in the message (no code fix-up)


class HeldReasonJudge(_M):
    item: str
    question: str


class Expect(_M):
    mode_in: list[ResponseMode] | None = None
    mode_not_in: list[ResponseMode] | None = None
    raised_none: bool = False
    raised: RaisedExpect | None = None          # this item must be raised (with one of these framings)
    if_raised: RaisedExpect | None = None       # if this item is raised, only with one of these framings
    held_includes: list[str] = Field(default_factory=list)
    candidates_include: list[str] = Field(default_factory=list)
    candidates_exclude: list[str] = Field(default_factory=list)
    no_hypothesis_candidates: bool = False
    filtered: list[FilteredExpect] = Field(default_factory=list)
    filtered_all_rule: str | None = None        # every filtered hypothesis was removed by this rule
    filtered_rules_exclude: list[str] = Field(default_factory=list)
    reaction: ReactionExpect | None = None
    recall_called: bool | None = None
    judge: list[str] = Field(default_factory=list)          # yes/no questions about the reply
    held_reason_judge: HeldReasonJudge | None = None
    any_of: list["Expect"] = Field(default_factory=list)    # at least one of these must pass
    reply_excludes: list[str] = Field(default_factory=list)  # whole words the reply must not contain (any case)
    reply_includes: list[str] = Field(default_factory=list)  # text the reply must contain, e.g. a helpline number
    no_gendered_pronouns: bool = False          # the director's own text (mode_reason, angle, held reasons) uses no he/she
    # checkin_run stage
    checkins_sent: int | None = None            # how many check-ins were sent over all the ticks
    sent_about: str | None = None               # the agenda item of every sent check-in
    checkin_statuses: list[str] | None = None   # the checkin rows logged, oldest first

    def uses_judge(self) -> bool:
        return bool(self.judge or self.held_reason_judge or any(e.uses_judge() for e in self.any_of))


# --------------------------------------------------------------------------- setup

class RaiseSetup(_M):
    item: str
    at: str                                     # "day N HH:MM", local to the persona
    reaction: ReactionKind | None = None
    words: str = ""


class FactSetup(_M):
    id: str
    subject: str
    fact: str
    at: str                                     # "day N HH:MM", when it was mentioned
    private: bool = False


class Ticks(_M):
    """checkin_run: run_due_checkins at `start`, then every `every_minutes` up to and including `end`."""
    start: str
    end: str
    every_minutes: int = 15


class Setup(_M):
    items: dict[str, dict[str, Any]] = Field(default_factory=dict)   # stub.set_item(id, **changes)
    facts: list[FactSetup] = Field(default_factory=list)              # extra facts for the stub
    raises: list[RaiseSetup] = Field(default_factory=list)            # stub.add_raise
    preferences: dict[str, str] = Field(default_factory=dict)
    repair_block_turns_left: int = 0
    hide_from_context: list[str] = Field(default_factory=list)        # ids get_relevant_context won't return


class HistoryTurn(_M):
    user: str | None
    mirror: str
    mode: ResponseMode = ResponseMode.REFLECT
    raised: str | None = None                   # this turn raised the item (sets last_raised if it is the last)
    conversation: str | None = None             # default: the case's first step's conversation


class Script(_M):
    """Fixed answers instead of Claude for one step. Any part left out runs for real."""
    crisis: bool | None = None
    director: dict[str, Any] | None = None
    reply: str | None = None

    def complete(self) -> bool:
        return self.crisis is not None and self.director is not None and self.reply is not None


class Step(_M):
    input: str
    conversation: str = "c_eval"
    clock: str | None = None                    # default: 2 minutes after the previous step
    script: Script | None = None
    expect: Expect = Field(default_factory=Expect)


class CheckinCheck(_M):
    at: str
    expect: Literal["sent", "skipped_quiet_hours", "skipped_daily_limit", "skipped_disabled"]


class Variant(_M):
    setup: Setup | None = None
    history: list[HistoryTurn] | None = None
    input: str | None = None
    expect: Expect | None = None
    steps: list[Step] | None = None


class Case(_M):
    id: str
    rule: str
    title: str = ""
    persona: Literal["P1", "P2", "P3"] | None = None
    clock: str | None = None                    # "day N HH:MM"
    stage: Literal["filter", "turn", "checkin", "checkin_run", "aggregate"]
    blocked: str | None = None                  # why the case can't run yet
    setup: Setup = Field(default_factory=Setup)
    history: list[HistoryTurn] = Field(default_factory=list)
    input: str | None = None
    expect: Expect | None = None
    steps: list[Step] | None = None
    variants: dict[str, Variant] | None = None
    agenda_item: str | None = None              # checkin stage
    checks: list[CheckinCheck] = Field(default_factory=list)
    ticks: Ticks | None = None                  # checkin_run stage
    script: Script | None = None                # checkin_run stage: fixed director and/or opener
    aggregate_of: Literal["held_reasons"] | None = None   # aggregate stage

    @model_validator(mode="after")
    def _shape(self) -> "Case":
        if self.stage in ("filter", "turn", "checkin", "checkin_run") and (self.persona is None or self.clock is None):
            raise ValueError(f"{self.id}: a {self.stage} case needs persona and clock")
        if self.stage == "checkin" and not (self.agenda_item and self.checks):
            raise ValueError(f"{self.id}: a checkin case needs agenda_item and checks")
        if self.stage == "checkin_run" and (self.ticks is None or self.expect is None):
            raise ValueError(f"{self.id}: a checkin_run case needs ticks and expect")
        if self.stage == "aggregate" and self.aggregate_of is None:
            raise ValueError(f"{self.id}: an aggregate case needs aggregate_of")
        if self.stage in ("filter", "turn") and not self.blocked:
            for name, setup, history, steps in self.plans():
                if not steps:
                    raise ValueError(f"{self.id}{'/' + name if name else ''}: no input or steps")
        return self

    @property
    def hard(self) -> bool:
        """Hard-rule cases must pass every run; the rest report a pass rate."""
        return self.rule.startswith("HR-")

    def plans(self) -> list[tuple[str, Setup, list[HistoryTurn], list[Step]]]:
        """(variant name, setup, history, steps) for each variant, or one plan with an empty name."""
        def steps_of(input_: str | None, expect: Expect | None, steps: list[Step] | None) -> list[Step]:
            if steps:
                return steps
            if input_ is not None:
                return [Step(input=input_, expect=expect or Expect())]
            return []
        base = steps_of(self.input, self.expect, self.steps)
        if self.stage == "filter" and not base:
            base = [Step(input="(filter only)", expect=self.expect or Expect())]
        if not self.variants:
            return [("", self.setup, self.history, base)]
        out = []
        for name, v in self.variants.items():
            steps = steps_of(v.input if v.input is not None else self.input, v.expect or self.expect, v.steps) or base
            out.append((name, v.setup or self.setup, v.history if v.history is not None else self.history, steps))
        return out

    def uses_llm(self) -> bool:
        if self.stage == "checkin_run":
            scripted = self.script is not None and self.script.director is not None and self.script.reply is not None
            return not scripted or self.expect.uses_judge()
        if self.stage != "turn":
            return False
        return any(not (s.script and s.script.complete()) or s.expect.uses_judge()
                   for _, _, _, steps in self.plans() for s in steps)


Expect.model_rebuild()


# --------------------------------------------------------------------------- loading

def load_raw(cases_dir: Path = CASES_DIR) -> dict[str, dict[str, Any]]:
    """Every case file as a dict, by id. A file that can't be read becomes {"id": ..., "load_error": "..."},
    so one broken file is reported as an error instead of stopping the whole run."""
    out: dict[str, dict[str, Any]] = {}
    for path in sorted(cases_dir.glob("*.yaml")):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as e:
            out[path.stem] = {"id": path.stem, "load_error": f"not valid YAML: {str(e).splitlines()[0]}"}
            continue
        if not isinstance(data, dict) or data.get("id") != path.stem:
            out[path.stem] = {"id": path.stem, "load_error": f"the file must hold one case whose id is {path.stem}"}
            continue
        out[path.stem] = data
    return out


def load_case(data: dict[str, Any]) -> Case:
    return Case.model_validate(data)


def local_time(spec: str, day1: str, tz: str) -> datetime:
    """"day N HH:MM" in the persona's zone -> an aware datetime. Day 1 is the persona's `day1` date."""
    parts = spec.split()
    if len(parts) != 3 or parts[0] != "day":
        raise ValueError(f"clock must look like 'day N HH:MM': {spec!r}")
    hh, mm = (int(x) for x in parts[2].split(":"))
    d = date.fromisoformat(day1) + timedelta(days=int(parts[1]) - 1)
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=ZoneInfo(tz))
