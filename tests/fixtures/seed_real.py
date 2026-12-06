"""Load a persona fixture into a REAL participant file, through the contract only.

The real Understanding is driven with record_observation, replaying the persona's episodes, and a scripted
FakeLLM answers its prompts so the stored facts, hypotheses and agenda match the fixture. Nothing here reads
or writes an understanding table directly (decision 0016): ids are looked up through get_relevant_context
and get_due_agenda, so the real ids (h_..., ag_...) differ from the fixture's.

Used by the contract tests (tests/contract/) and by `python -m tests.fixtures.seed_real P1 <folder>`.
Approximations: hypotheses are proposed on the persona's last episodes (two per episode, the real limit), and
an agenda item is planned on the first turn where everything it links exists (so a persistent item's
created_at and review_at can be later than in the fixture).
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from src import clock
from src.contract import Confidence, ConversationState, Episode
from src.llm import FakeLLM
from src.understanding import store
from src.understanding.service import Understanding
from tests.fixtures.stub import load_persona

PER_EPISODE = 2   # src/understanding/hypotheses.py: limit of new hypotheses per episode
_PROPOSED = re.compile(r"^- (h_\w+) · \S+ · \S+ · (.+)$", re.M)   # how evaluate_hypotheses lists proposed items


@dataclass
class SeededPersona:
    name: str
    participant_id: str
    timezone: str
    mirror: Understanding
    llm: FakeLLM
    raw: dict[str, Any]
    ids: dict[str, str] = field(default_factory=dict)    # fixture id -> real id (active hypotheses, facts, agenda)


def seed_persona(name: str, data_dir: str | Path) -> SeededPersona:
    raw = load_persona(name)
    episodes = raw["episodes"]
    # The real side keeps at most 2 new hypotheses per episode, so spread them over the last episodes.
    seedable = [h for h in raw["hypotheses"] if h["status"] in ("active", "proposed")]
    n_eps = -(-len(seedable) // PER_EPISODE)
    if n_eps > len(episodes):
        raise ValueError(f"{name}: too many hypotheses for its episodes")
    proposed_on = {episodes[len(episodes) - n_eps + i // PER_EPISODE]["id"]: [] for i in range(len(seedable))}
    for i, h in enumerate(seedable):
        proposed_on[episodes[len(episodes) - n_eps + i // PER_EPISODE]["id"]].append(h)
    current: dict[str, Any] = {}
    to_activate = {h["statement"]: h for h in raw["hypotheses"] if h["status"] == "active"}
    statement_to_fixture = {h["statement"]: h["id"] for h in raw["hypotheses"]}

    def extract(v):
        return {"facts": [{"subject": f["subject"], "fact": f["fact"], "private": f["private"]}
                          for f in raw["facts"] if f["source_episode_id"] == current["episode"]]}

    def generate(v):
        out = []
        for h in proposed_on.get(current["episode"], []):
            sens = h["sensitivity"]
            out.append({"statement": h["statement"], "type": h["type"], "category": h["category"],
                        "supporting_episode_ids": [current["episode"]], "rationale": "seeded from the persona fixture",
                        "sensitivity": {"description": sens["description"], "types": sens["types"]} if sens else None,
                        "private": h["private"]})
        return {"hypotheses": out}

    def evaluate(v):
        out = []
        for hid, statement in _PROPOSED.findall(v["proposed_hypotheses"]):
            h = to_activate.get(statement.strip())
            if h:
                out.append({"hypothesis_id": hid, "decision": "activate", "confidence": h["confidence"],
                            "basis": h["basis"]})
        return {"evaluations": out}

    def plan(v):
        _refresh_ids(seeded, statement_to_fixture, agenda=False)   # hypotheses activated earlier in this turn
        items = []
        for a in raw["agenda"]:
            links = [current["ids"].get(x) for x in a["linked_item_ids"]]
            if None in links or a["id"] in current["planned"]:
                continue
            item = {"description": a["description"], "lifecycle_mode": a["lifecycle_mode"], "linked_item_ids": links}
            if a["lifecycle_mode"] == "time-bounded":
                item.update(due_at=a["due_at"], expires_at=a["expires_at"])
            else:
                item.update(review_every_days=a.get("review_every_days") or 7)
            current["planned"].add(a["id"])
            items.append(item)
        return {"items": items}

    llm = FakeLLM({"extract_facts": extract, "generate_hypotheses": generate, "evaluate_hypotheses": evaluate,
                   "plan_agenda": plan})
    pid = raw["participant_id"]
    first = _t(episodes[0]["at"])
    if not clock.is_frozen():
        clock.freeze(first - timedelta(minutes=5))
    if clock.now() > first:
        raise ValueError(f"the clock ({clock.now()}) is already past {name}'s first episode ({first})")
    store.create_participant(pid, raw["timezone"], data_dir)
    mirror = Understanding(data_dir, llm=llm)
    seeded = SeededPersona(name, pid, raw["timezone"], mirror, llm, raw)
    current.update(ids=seeded.ids, planned=set())

    for e in episodes:
        at = _t(e["at"])
        if at > clock.now():
            clock.advance(at - clock.now())
        current["episode"] = e["id"]
        _refresh_ids(seeded, statement_to_fixture)        # so plan() can link facts stored on earlier turns
        mirror.record_observation(Episode(participant_id=pid, surfaced_item_ids=[], at=clock.now(),
                                          **{k: v for k, v in e.items() if k != "at"}))
        _refresh_ids(seeded, statement_to_fixture)
    return seeded


def _t(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _refresh_ids(seeded: SeededPersona, statement_to_fixture: dict[str, str], agenda: bool = True) -> None:
    state = ConversationState(participant_id=seeded.participant_id, conversation_id="seed", current_message="",
                              now=clock.now())
    for item in seeded.mirror.get_relevant_context(state, Confidence.SPECULATIVE).items:
        if item.kind == "hypothesis" and item.statement in statement_to_fixture:
            seeded.ids[statement_to_fixture[item.statement]] = item.id
        elif item.kind == "fact":
            for f in seeded.raw["facts"]:
                if f["subject"] == item.subject and f["fact"] == item.fact:
                    seeded.ids[f["id"]] = item.id
    if agenda:   # only due items are visible through the contract; tests look agenda items up when due
        for item in seeded.mirror.get_due_agenda(seeded.participant_id, clock.now()):
            for a in seeded.raw["agenda"]:
                if a["description"] == item.description:
                    seeded.ids[a["id"]] = item.id


if __name__ == "__main__":       # python -m tests.fixtures.seed_real P1 data/participants
    if len(sys.argv) != 3:
        sys.exit("usage: python -m tests.fixtures.seed_real <P1|P2|P3> <folder>")
    s = seed_persona(sys.argv[1], sys.argv[2])
    print(f"{s.participant_id}: {len(s.ids)} fixture items loaded into {store.participant_path(s.participant_id, sys.argv[2])}")
