"""A week with Mirror's understanding side: one made-up user, Monday to Friday, on the simulated clock.

    .venv\\Scripts\\python -m src.understanding.week_demo

Sam is made up for this demo. His goal: the gym twice a day (morning and evening), Monday to Friday. The fake
LLM is scripted, so the run is the same every time and needs no API key. Every rule in between is the real
code: storage, evaluation caps, feedback as evidence, the say-so rule in reflection, the agenda on the
clock, retrieval.

Each day prints what was said, what was stored, the beliefs (confidence and basis), and what changed and
why, taken from the revision log. Each night reflection runs (by hand, as in the prototype). On Friday
it prints the due agenda and what the chat side would receive.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from src import clock, db
from src.contract import Confidence, ConversationState, Episode, ReactionKind, ResponseMode, UserReaction
from src.llm import FakeLLM
from src.understanding import agenda, facts, hypotheses, store
from src.understanding.service import Understanding

PID = "p_sam"
NAME = "Sam"
TZ = ZoneInfo("America/New_York")
MONDAY = datetime(2026, 11, 30, tzinfo=TZ)
DAY_NAMES = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY"]

HARSH = "Is hard on himself when he misses a workout."
EVENING = "Evening workouts are harder for him after long workdays."
LATE_CLASS = "Skips evening workouts on days with late classes."
TENDER = {"description": "He calls himself lazy when he misses a session.",
          "types": ["self-image-touch", "failure-or-shame"]}


def local(day: int, hh: int, mm: int = 0) -> datetime:
    return (MONDAY + timedelta(days=day)).replace(hour=hh, minute=mm)


def fmt(dt: datetime | None) -> str:
    if dt is None:
        return "-"
    t = dt.astimezone(TZ)
    return f"{t:%a} {t:%H:%M}"


class Week:
    def __init__(self, folder: str):
        self.folder = folder
        self.turn = 0
        self.script: dict = {}                    # what the fake LLM answers for the current turn
        self.night: list = []                      # what the fake reflector answers tonight
        self.llm = FakeLLM({"extract_facts": self._facts, "generate_hypotheses": self._hyps,
                            "evaluate_hypotheses": self._evals, "plan_agenda": self._plan,
                            "reflect": lambda v: {"decisions": self.night}})
        self.mirror = Understanding(folder, llm=self.llm)
        self.said: list[str] = []
        self.notes: list[str] = []

    # ---------------------------------------------------------------- looking things up by name
    def conn(self):
        return store.open_participant(PID, self.folder)

    def hid(self, statement: str) -> str:
        c = self.conn()
        try:
            return next(h.id for h in hypotheses.list_hypotheses(c) if h.statement == statement)
        finally:
            c.close()

    def fid(self, subject: str) -> str:
        c = self.conn()
        try:
            return next(f.id for f in facts.current_facts(c) if f.subject == subject)
        finally:
            c.close()

    # ---------------------------------------------------------------- the scripted fake LLM
    def _facts(self, v):
        out = []
        for f in self.script.get("facts", []):
            f = dict(f)
            if f.get("replaces"):
                f["replaces_fact_id"] = self.fid(f.pop("replaces"))
            out.append(f)
        return {"facts": out}

    def _hyps(self, v):
        out = []
        for h in self.script.get("hyps", []):
            h = dict(h)
            out.append(dict(h, supporting_episode_ids=h.pop("evidence", None) or [f"ep_{self.turn}"]))
        return {"hypotheses": out}

    def _evals(self, v):
        out = []
        for hid, statement in re.findall(r"^- (h_\w+) · \S+ · \S+ · (.+)$", v["proposed_hypotheses"], re.M):
            if statement in self.script.get("evals", {}):
                confidence, basis = self.script["evals"][statement]
                out.append({"hypothesis_id": hid, "decision": "activate", "confidence": confidence, "basis": basis})
        return {"evaluations": out}

    def _plan(self, v):
        out = []
        for item in self.script.get("plan", []):
            item = dict(item)
            item["linked_item_ids"] = [self.fid(x[5:]) if x.startswith("fact:") else self.hid(x[4:])
                                       for x in item.pop("links")]
            out.append(item)
        return {"items": out}

    # ---------------------------------------------------------------- what happens
    def at(self, when: datetime) -> None:
        clock.advance(when - clock.now())

    def turn_(self, when, conversation, user, mirror, mode=ResponseMode.REFLECT, raise_=None, by="user", **script):
        self.at(when)
        self.turn += 1
        self.script = script
        surfaced = [self.hid(raise_)] if raise_ else []
        self.mirror.record_observation(Episode(
            id=f"ep_{self.turn}", participant_id=PID, conversation_id=conversation, turn_index=self.turn,
            user_text=user, assistant_text=mirror, response_mode=mode, surfaced_item_ids=surfaced,
            initiated_by=by, at=clock.now()))
        if by == "mirror":
            self.said.append(f"  {fmt(clock.now())}  Mirror (check-in): {mirror}\n"
                             f"             {NAME}: {user}   [ep_{self.turn}]")
        else:
            self.said.append(f"  {fmt(clock.now())}  {NAME}: {user}   [ep_{self.turn}]\n"
                             f"             Mirror: {mirror}" + ("   (raises a belief)" if raise_ else ""))
        self.script = {}

    def react(self, statement, kind, words, conversation, labeled_by="llm"):
        clock.advance(minutes=1)
        self.mirror.record_response(PID, self.hid(statement), UserReaction(
            kind=kind, user_words=words, conversation_id=conversation, at=clock.now(), labeled_by=labeled_by))
        where = "beliefs view, 'this is wrong'" if labeled_by == "user" else "labeled by the director"
        self.said.append(f"  {fmt(clock.now())}  reaction ({where}): {kind.value}: \"{words}\"")

    def reflect(self, when, decisions):
        self.at(when)
        self.night = decisions
        out = self.mirror.reflect(PID)
        parts = [f"kept {len(out.kept)}"]
        parts += [f"retracted \"{self._name(i)}\"" for i in out.retracted]
        parts += [f"superseded {self._name(o)} -> {self._name(n)}" for o, n in out.superseded.items()]
        parts += [f"reactivated {self._name(i)}" for i in out.reactivated]
        parts += [f"REFUSED a decision on \"{self._name(i)}\": {why}" for i, why in out.ignored]
        parts += [f"agenda expired: {len(out.agenda_expired)}"] if out.agenda_expired else []
        self.notes.append(f"  {fmt(clock.now())}  nightly reflection: " + "; ".join(parts))

    def _name(self, hid: str) -> str:
        c = self.conn()
        try:
            h = hypotheses.get_hypothesis(c, hid)
            return h.statement if h else hid
        finally:
            c.close()

    # ---------------------------------------------------------------- the daily report
    def report(self, day: int) -> None:
        start, end = db.to_db_time(local(day, 0)), db.to_db_time(local(day + 1, 0))
        c = self.conn()
        try:
            print(f"\n{'=' * 100}\n{DAY_NAMES[day]}  {local(day, 0):%b} {local(day, 0).day}\n{'=' * 100}")
            print("What happened:")
            print("\n".join(sorted(self.said + self.notes, key=lambda line: line[:12])))   # by time of day
            self.said, self.notes = [], []

            new_facts = c.execute("SELECT * FROM shared_fact WHERE mentioned_at >= ? AND mentioned_at < ?"
                                  " ORDER BY mentioned_at, rowid", (start, end)).fetchall()
            new_agenda = c.execute("SELECT * FROM agenda_item WHERE created_at >= ? AND created_at < ?",
                                   (start, end)).fetchall()
            closed = c.execute("SELECT * FROM agenda_item WHERE closed_at >= ? AND closed_at < ?",
                               (start, end)).fetchall()
            print("\nStored today:")
            n_eps = c.execute("SELECT count(*) FROM episode WHERE at >= ? AND at < ?", (start, end)).fetchone()[0]
            print(f"  episodes: {n_eps} turn{'s' if n_eps != 1 else ''}, word for word")
            for f in new_facts:
                replaced = c.execute("SELECT fact FROM shared_fact WHERE superseded_by = ?", (f["id"],)).fetchone()
                print(f"  fact:   {f['subject']}: {f['fact']}" + (f"   (replaces: \"{replaced['fact']}\")" if replaced else ""))
            for a in new_agenda:
                when = (f"due {fmt(db.from_db_time(a['due_at']))}, expires {fmt(db.from_db_time(a['expires_at']))}"
                        if a["lifecycle_mode"] == "time-bounded"
                        else f"review every {a['review_every_days']} days, first {fmt(db.from_db_time(a['review_at']))}")
                print(f"  agenda: + [{a['lifecycle_mode']}] {a['description']}   ({when})")
            for a in closed:
                print(f"  agenda: closed [{a['status']}] {a['description']}")

            print("\nWhat changed and why (from the revision log):")
            revs = c.execute("SELECT r.*, h.content FROM revision r JOIN hypothesis h ON h.id = r.item_id"
                             " WHERE r.at >= ? AND r.at < ? ORDER BY r.at, r.rowid", (start, end)).fetchall()
            if not revs:
                print("  (no belief changed)")
            last = None
            for r in revs:
                if r["content"] != last:
                    print(f"  \"{r['content']}\"")
                    last = r["content"]
                trig = r["trigger_kind"] + (f" {r['trigger_id']}" if r["trigger_kind"] in ("episode", "reaction") else "")
                if r["field"] == "created":
                    born = json.loads(r["new"])
                    if born.get("status") == "active":       # made by reflection, replacing another guess
                        capped = (" (capped at 3: never raised yet)" if "capped" in (r["note"] or "") else "")
                        print(f"     created as active, confidence {born['confidence']}{capped}   [{trig}]")
                    else:
                        print(f"     created as proposed   [{trig}]")
                elif r["field"] == "basis":
                    old, new = json.loads(r["old"]) if r["old"] else "", json.loads(r["new"])
                    added = new[len(old):].strip() if old and new.startswith(old) else new
                    print(f"     basis {'+' if old else '='} {added}")
                elif r["field"] in ("status", "confidence", "superseded_by"):
                    old = r["old"].strip('"') if r["old"] else "-"
                    print(f"     {r['field']}: {old} -> {r['new'].strip(chr(34))}   [{trig}]")

            print("\nBeliefs at the end of the day:")
            for h in hypotheses.list_hypotheses(c):
                conf = f"{h.confidence} {Confidence(h.confidence).name}" if h.confidence else "-"
                tender = "   (tender topic)" if h.sensitivity else ""
                print(f"  [{h.status:<9} confidence {conf:<14}] {h.statement}{tender}")
                print(f"      basis: {h.basis}")
        finally:
            c.close()


def run(folder: str) -> None:
    clock.freeze(local(0, 6))
    store.create_participant(PID, "America/New_York", folder)
    w = Week(folder)
    P = ResponseMode

    # ------------------------------------------------------------------ Monday: morning yes, evening no
    w.turn_(local(0, 7, 30), "c_mon1",
            "Morning gym done! My goal this week: twice a day, morning and evening, Monday to Friday.",
            "Strong start. What's the plan for tonight?",
            facts=[{"subject": "gym goal", "fact": "Twice a day, morning and evening, Monday to Friday.",
                    "private": False}],
            plan=[{"description": "Check how the twice-a-day gym plan is going", "lifecycle_mode": "persistent",
                   "review_every_days": 4, "links": ["fact:gym goal"], "rationale": "A goal he set for the week."}])
    w.turn_(local(0, 20, 30), "c_mon2", "Skipped the evening session, too tired after work. I'm so lazy.",
            "One missed session after a full day of work. How are you feeling now?",
            hyps=[{"statement": HARSH, "type": "tendency", "category": "self-view", "sensitivity": TENDER,
                   "rationale": "Called himself lazy after one missed session."}],
            evals={HARSH: (1, "Called himself lazy after missing one evening session (ep_2). A single remark.")})
    w.reflect(local(0, 23, 30), [{"hypothesis_id": w.hid(HARSH), "action": "keep", "reason": "One remark."}])
    w.report(0)

    # ------------------------------------------------------------------ Tuesday: both; a guess forms and is raised
    w.turn_(local(1, 7), "c_tue1", "Morning session done.", "Nice, two mornings in a row.")
    w.turn_(local(1, 19, 30), "c_tue2", "Made the evening session too, but it was a slog after a 10-hour workday.",
            "Both sessions today, even after a long day.",
            hyps=[{"statement": EVENING, "type": "pattern", "category": "health-habits", "evidence": ["ep_2", "ep_4"],
                   "rationale": "Monday's skip and Tuesday's slog both came after work."}],
            evals={EVENING: (2, "Skipped Monday evening, too tired after work (ep_2); Tuesday's evening session "
                                "was a slog after a 10-hour workday (ep_4). Two evenings, one context.")})
    w.turn_(local(1, 19, 40), "c_tue2", "Legs are dead.",
            "I wonder if evening workouts get harder after a long workday?", P.OFFER_HYPOTHESIS, raise_=EVENING)
    w.turn_(local(1, 19, 45), "c_tue2", "Kind of. Monday I was also just not feeling it.",
            "That makes sense. Some evenings are like that.")
    w.react(EVENING, ReactionKind.PARTLY, "Kind of. Monday I was also just not feeling it.", "c_tue2")
    w.reflect(local(1, 23, 30), [{"hypothesis_id": w.hid(s), "action": "keep", "reason": "Still fits."}
                                 for s in (HARSH, EVENING)])
    w.report(1)

    # ------------------------------------------------------------------ Wednesday: no gym; rejection; say-so refused
    w.at(local(2, 12))
    w.react(EVENING, ReactionKind.REJECTED, "Wednesdays I have late classes, not work.", "beliefs_view",
            labeled_by="user")
    w.turn_(local(2, 21, 30), "c_wed", "No gym today at all. Class ran until 9.",
            "Long day. Tomorrow's a fresh start.",
            facts=[{"subject": "Wednesday class", "fact": "Runs until 9 pm.", "private": False}])
    w.reflect(local(2, 23, 30), [
        {"hypothesis_id": w.hid(EVENING), "action": "retract", "counter_evidence_ids": ["ep_6"],
         "reason": "He disagreed when it was raised (ep_6) and marked it wrong."},
        {"hypothesis_id": w.hid(HARSH), "action": "keep", "reason": "One remark."}])
    w.report(2)

    # ------------------------------------------------------------------ Thursday: morning; the check-in comes due
    w.turn_(local(3, 7), "c_thu1", "Morning done. Evening session tonight too, no class on Thursdays.",
            "Good luck tonight.",
            facts=[{"subject": "Thursday evening workout", "fact": "Planned for Thursday evening.", "private": False}],
            plan=[{"description": "Ask how the evening workout went", "lifecycle_mode": "time-bounded",
                   "due_at": local(3, 21).isoformat(), "expires_at": local(4, 12).isoformat(),
                   "links": ["fact:Thursday evening workout"], "rationale": "He planned it this morning."}])
    w.at(local(3, 21))
    due = w.mirror.get_due_agenda(PID, clock.now())
    w.notes.append(f"  {fmt(clock.now())}  get_due_agenda -> {[a.description for a in due]}")
    w.turn_(local(3, 21, 1), "c_thu2", "Went great, even after a full workday. Felt strong.",
            "How did the evening workout go?", P.CHECK_IN, by="mirror",
            facts=[{"subject": "Thursday evening workout", "fact": "Done after a full workday; felt strong.",
                    "private": False, "replaces": "Thursday evening workout"}])
    for a in due:
        w.mirror.mark_agenda_done(PID, a.id)
        w.notes.append(f"  {fmt(clock.now())}  mark_agenda_done(\"{a.description}\")")
    w.reflect(local(3, 23, 30), [{"hypothesis_id": w.hid(s), "action": "keep", "reason": "Wait for more evenings."}
                                 for s in (HARSH, EVENING)])
    w.report(3)

    # ------------------------------------------------------------------ Friday: both; reflection has real evidence
    w.turn_(local(4, 7), "c_fri1", "Morning session done.", "Four mornings out of five.")
    w.turn_(local(4, 18, 30), "c_fri2", "Evening session done too, after a long day at work.",
            "That's both today. How does the week feel?")
    w.reflect(local(4, 22), [
        {"hypothesis_id": w.hid(EVENING), "action": "supersede", "new_evidence_ids": ["ep_7", "ep_9", "ep_11"],
         "reason": "After full workdays he trained fine on Thursday (ep_9) and Friday (ep_11); the evening he skipped "
                   "entirely was Wednesday, when class ran until 9 (ep_7). Late classes fit better than long workdays.",
         "replacement": {"statement": LATE_CLASS, "type": "pattern", "category": "routines", "confidence": 2}},
        {"hypothesis_id": w.hid(HARSH), "action": "keep", "reason": "Still one remark."}])
    w.report(4)

    print(f"\n{'=' * 100}\nFRIDAY 22:30: what the chat side would get\n{'=' * 100}")
    w.at(local(4, 22, 30))
    print("get_due_agenda (Friday 22:30):")
    for a in w.mirror.get_due_agenda(PID, clock.now()):
        print(f"  DUE  [{a.lifecycle_mode.value}] {a.description}")
    ctx = w.mirror.get_relevant_context(ConversationState(participant_id=PID, conversation_id="c_fri3",
                                                          current_message="hey", now=clock.now()))
    print("\nget_relevant_context: only active beliefs, plus current facts")
    for i in ctx.items:
        if i.kind == "hypothesis":
            tender = "   <- tender and SPECULATIVE: the director should hold it" if i.sensitivity else ""
            history = "; ".join(f"{fmt(r.raised_at)} {r.reaction.value if r.reaction else 'no reaction'}"
                                for r in i.times_raised) or "never raised"
            print(f"  belief  confidence {i.confidence.value}: {i.statement}  (raise history: {history}){tender}")
            if i.statement == LATE_CLASS and i.times_raised:
                print("          ^ inherited from the guess it replaced, so the director still sees that history")
        else:
            print(f"  fact    {i.subject}: {i.fact}")
    print("  (the old 'long workdays' guess is not there; it is kept in the file, superseded, with its history)")
    print("\nrecall(\"what time does my Wednesday class end\"):")
    for r in w.mirror.recall(PID, "what time does my Wednesday class end"):
        print(f"  {r.kind}: " + (f"{r.subject}: {r.fact}" if r.kind == "fact" else f"\"{r.excerpt}\" ({r.episode_id})"))


if __name__ == "__main__":
    folder = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="mirror-week-")
    run(folder)
    print(f"\nParticipant file: {store.participant_path(PID, folder)}")
