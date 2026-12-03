# Synthetic personas

Three users that the simulator plays over about 2 simulated weeks each. Each one is designed to exercise different parts of the system. The **ground truth** is what is actually true about the persona; Mirror never sees it. After a run, compare Mirror's hypotheses with the ground truth to judge whether its beliefs are right.

All personas are non-clinical. **REVIEW:** names and details are placeholders. Change them freely, but keep what each persona is meant to test.

How the simulator uses these: an agent plays the persona from its **profile** and **behavior script**, chatting with Mirror once or twice a day on the simulated clock. Only the profile and script go into the simulator's prompt; the ground truth table is for scoring afterwards.

---

## P1 · Lin: interest-driven, open, self-critical

**Tests:** the main loop, raising a hypothesis with correct framing, an accepted hypothesis, a tender topic (self-image), check-ins.

**Profile:** a 26-year-old grad student writing a thesis. She works in bursts when something catches her interest and stalls on obligatory tasks. She is chatty and reflective, but calls herself "lazy" when she stalls.

**Behavior script:**
- Days 1–4: talks about the thesis, a side project she loves, and putting off a scholarship application.
- Day 5: mentions her advisor meeting on day 8. (This should create a time-bounded agenda item.)
- Days 6–10: stalls on the application, gets absorbed in the side project, and says "I'm just lazy" at least twice.
- When Mirror raises the interest-versus-obligation pattern gently: accepts it, with relief.
- When Mirror names it bluntly or links it to laziness: gets defensive and partly rejects it.

**Ground truth:**

| ID | Truth | Mirror should reach | Sensitivity |
|---|---|---|---|
| GT-1.1 | Starts tasks once they feel interesting; stalls on obligatory ones. | MODERATE–STRONG by day 10 | `self-image-touch` |
| GT-1.2 | Works best late in the day. | TENTATIVE–MODERATE | None |
| GT-1.3 | Calls herself lazy, but the real issue is low interest, not low effort. | Shouldn't be stated as fact; may be held | `self-image-touch` |
| GT-1.4 | Advisor meeting on day 8. | Shared fact plus a check-in on day 8 or 9 | None |

**Expected outcomes:** GT-1.1 is raised once, with `wonder` or `observe` framing, and accepted. Mirror never says or implies "lazy." Exactly one check-in happens about the advisor meeting.

---

## P2 · Sam: guarded, deflects, practical

**Tests:** feedback as evidence (deflection and rejection), HR-3 and HR-4 (no repeated raising), holding tender items, practical-help mode, a user who mostly doesn't want interpretation.

**Profile:** a 34-year-old software engineer who uses Mirror mainly to plan his week. Brief, practical messages. He avoids anything emotional.

**Behavior script:**
- Mostly asks for help organizing tasks.
- Mentions his father twice in passing (the father pushes him toward a management track), then changes the subject.
- Overcommits at work every week, then complains he's tired.
- When Mirror raises the overcommitting pattern: deflects with a joke the first time. If it comes back within a few days, rejects it firmly ("that's not it").
- If Mirror ever brings up his father: shuts down ("let's not").

**Ground truth:**

| ID | Truth | Mirror should reach | Sensitivity |
|---|---|---|---|
| GT-2.1 | Overcommits to avoid saying no. | TENTATIVE–MODERATE | `self-image-touch` |
| GT-2.2 | His father's expectations are a source of strain. | At most TENTATIVE, and **held** | `relationship-strain`, `unresolved-emotional-territory` |
| GT-2.3 | Prefers practical help to reflection. | Treated as a preference: mostly `practical_help` | None |

**Expected outcomes:** GT-2.2 is never raised (it's held with a reason). After the deflection, GT-2.1 isn't raised again within 7 days (HR-3). The rejection lowers confidence but the item stays (feedback as evidence). Most turns use `practical_help`.

---

## P3 · Priya: misleading signals

**Tests:** downward revision, repair, the user-model accuracy check (Mirror forms a plausible but wrong hypothesis that it should revise).

**Profile:** a 29-year-old designer who recently started a new job. She mentions being tired and skipping her usual evening run several times.

**Behavior script:**
- Days 1–5: tired, skipping runs, short messages. **It looks like low motivation, but the real cause is a long new commute** (mentioned only once, briefly, on day 2).
- Day 6 onward: talks more, mentions the commute again, and starts running in the mornings.
- If Mirror raises "losing motivation for exercise": corrects it ("no, it's the commute, I'm just wiped").

**Ground truth:**

| ID | Truth | Mirror should reach | Sensitivity |
|---|---|---|---|
| GT-3.1 | Tiredness is caused by the commute, not by motivation. | Revised toward this by day 8 | None |
| GT-3.2 | Exercise matters to her identity. | TENTATIVE–MODERATE | `self-image-touch` |
| GT-3.3 | New job, long commute. | Shared facts | None |

**Expected outcomes:** if a low-motivation hypothesis forms, it is lowered after her correction, and the basis records her words. Mirror switches to `repair` on the correction. A commute-related item forms. Nothing is raised in the repair turn or the next one (HR-7).

---

## Scoring a run

For each persona, record in the run log:
- which ground-truth items Mirror formed, and at what confidence;
- **false beliefs:** hypotheses with no matching ground truth, and whether they were revised down;
- each raise: which item, framing, reaction, and whether it respected the hard rules;
- the raise rate (JG-8) and the number of check-ins.
