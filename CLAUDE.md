# Mirror — prototype context for Claude Code

Read this file before working in this repo. It explains what Mirror is, which design decisions are settled, and what is in scope for the prototype. When the code and this file disagree, ask before "fixing" either. Update this file when a decision changes.

## Docs to read before working in an area

| Before you touch… | Read |
|---|---|
| anything (shared terms) | `docs/glossary.md` |
| hypothesis generation, revision, labeling | `docs/confidence-and-sensitivity.md` |
| the director, retrieval filters, the voice prompt | `docs/disclosure-policy.md` (every rule has an ID and linked evals) |
| the simulator or evals | `docs/personas.md`, `evals/CATALOGUE.md` |
| any table or migration | `docs/schema.md` |
| marking a task Done or Tested | `docs/definition-of-done.md` |
| logging, consent, export or deletion | `docs/study-protocol.md` |
| a settled design question | `docs/decisions/` |

If a change makes one of these docs wrong, update the doc in the same change.

## 1. What Mirror is

Mirror is an **interaction-first AI companion**. It helps with motivation, emotional patterns and everyday life, and it decides **how and when to help**. A **layered memory model of the user** supports that decision. It is not the product itself.

- **Context:** a two-person team project for a class. The prototype is used in a small user study.
- **Domain for the prototype:** motivation, procrastination and everyday self-understanding. It is **non-clinical**: Mirror is not therapy, diagnosis or mental-health monitoring. *(Which user group to target is still an open question. Change prompts and personas, not the architecture, if it changes.)*
- **The claim the prototype has to demonstrate:** Mirror's decisions about when and how to speak, based on what it has learned, feel helpful rather than intrusive. The tests and the study measure this.

## 2. Design principles (do not violate these)

1. **Belief and speech are separate operations.** What Mirror *believes* comes from evidence and reflection. What it *says* is decided by judgment about context, timing and the user's interaction preferences. Interaction settings never change beliefs, and beliefs never decide on their own what gets said.
2. **Visibility is computed, not stored.** Never add a `visible`, `shown_to_user` or similar flag to a memory item. Whether to surface something is decided at runtime by the disclosure layer.
3. **Judgment belongs in the right layer.** Contextual decisions, like what to disclose or when to raise something, do not go into item schemas.
4. **Summarize after reasoning, not before.** The processing cycle is: observation and analysis → hypothesis → evaluation → surface or hold → summary → reflection. Never summarize raw logs as the first step.
5. **User feedback is evidence, not a verdict.** When a user rejects a hypothesis, lower its confidence and record the reaction in its basis. Do **not** delete or overwrite it. How a person reacts is data in itself.
6. **Sensitivity and confidence interact.** The disclosure policy treats them together, never as independent thresholds.
7. **A field that is hard to specify usually holds two concepts.** Split it rather than tuning parameters.

## 3. Architecture

```
                 ┌──────────────────────────── INTERACTION (speech) ───────────────────────────┐
 user ──chat──▶  │ response-mode selector → disclosure policy → response generator → repair    │ ──▶ user
                 │ scheduled check-ins (from agenda)   ·   interaction preferences             │
                 └───────────────▲───────────────────────────────────────┬────────────────────┘
                                 │  interface contract (src/contract.py) │
                 ┌───────────────┴───────────────────────────────────────▼────────────────────┐
                 │ UNDERSTANDING (belief)                                                      │
                 │ episodic log → shared-context extraction → hypothesis generation            │
                 │ → evaluation / revision (feedback as evidence) → agenda → nightly reflection│
                 └─────────────────────────────────────────────────────────────────────────────┘
```

### Memory layers

| Layer | Purpose | Prototype status |
|---|---|---|
| Episodic | Raw record of conversations and events | **Build** |
| Shared context | Plain facts for natural recall: people, recent events, things the user said. No interpretation | **Build** |
| Layer 2: interpretive | Hypotheses about the user | **Build** (core) |
| Agenda (meta) | What Mirror intends to follow up on | **Build:** `time-bounded` and `persistent` modes only |
| Layer 3: narrative | Longer-running threads in the user's story | Deferred |
| Self-reflection (meta) | Mirror's reflection on its own reasoning | Deferred, except for one nightly reflection job (can be triggered manually) |

Layers link to each other by **pointers (IDs), not duplicated content**.

### Settled schema decisions

- Layer 2 items have **both `type` and `category`**. `type` is epistemological (what kind of claim it is); `category` is organizational (what area of life it concerns). Do not merge them.
- **Confidence** is a discrete **five-level anchored scale** and always comes with a required **`basis`** note. It is not a float.
- **Sensitivity is emotional sensitivity**: how raising a topic tends to land for *this* user. It is a stable property of the topic for this person, not their mood right now. It is stored as `{description, types[], trajectory}`. How it would land *at this moment* (contextual sensitivity) is decided by the disclosure layer, not stored.
- **Information sensitivity is a separate concept**, held in a `private` flag on items and facts (for example health details, or a third party's situation). Logging, export, the beliefs view and recall use it. Do not merge it into `sensitivity`.
- **`trajectory`** is an enum: `easing | stable | intensifying | unclear`. Store it, but nothing reads it in the prototype.
- **Revision history** is kept in a separate table as **deltas**, not full snapshots. In the prototype, an append-only revision log is acceptable.
- **`current_state`** (a narrative description) and **`status`** (an operational enum) are different fields. They apply to narrative threads, which are deferred.
- Agenda items use **`lifecycle_mode`**: `time-bounded | opportunity-bounded | persistent | recurrent`. Time-bounded items have an expiry date; persistent items have a periodic review. Do not add a generic staleness or TTL field.

## 4. Interface contract (understanding ↔ interaction)

`src/contract.py` defines it with typed Pydantic models and a `UnderstandingAPI` Protocol. Its `STATUS` line says whether it is DRAFT or FROZEN. **Once frozen, changes need both team members to agree, and `CONTRACT_VERSION` goes up by one.**

- `get_relevant_context(state: ConversationState, min_confidence) -> RelevantContext`. It returns two kinds of item in one list, told apart by `kind`:
  - `HypothesisItem`: confidence and basis, sensitivity and trajectory, `times_raised` (when each was raised and how the user reacted), and links to the agenda.
  - `SharedFact`: plain facts with no interpretation.
- `recall(participant_id, query) -> list[SharedFact | EpisodeSnippet]`. The voice's read-only lookup tool. It searches facts and past episodes, **never hypotheses**.
- `record_observation(episode: Episode) -> None`. Called once per turn. It may run in the background, so the caller must not depend on its effects within the same turn.
- `record_response(participant_id, hypothesis_id, reaction: UserReaction) -> None`. Records how the user reacted, including their own words verbatim. It is evidence that the belief pipeline weighs; it never overwrites the belief.
- `get_due_agenda(participant_id, now) -> list[AgendaItem]`
- `mark_agenda_done(participant_id, agenda_id) -> AgendaItem`. The interaction side calls it after a turn that addressed an agenda item: a time-bounded item closes; a persistent one stays open and its next review moves forward.

Every call takes a participant, because each participant has their own database file. Nothing in the contract says what to say or whether an item is visible.

The interaction side must run against a **fixture-backed stub** of this contract (`tests/fixtures/`), so the two halves can be developed and tested separately.

### What happens in each turn (interaction side)

```
0. Safety check (cheap)  → crisis? switch to SAFETY mode and skip the rest
1. Retrieve (code)       → get_relevant_context, plus hard-rule filters (e.g. rejected in the last 7 days → excluded)
2. Director (LLM)        → sees candidates with full metadata; returns DirectorDecision as JSON
                           (src/interaction/director_schema.py, prompts/director.md)
                           code then runs validate_against_candidates(), handled by kind (hard_rules.enforce_decision):
                           a bad raise is dropped and the mode falls back to REFLECT; bad fact ids, a reaction to an
                           item not raised last turn, or agenda ids that weren't due are dropped, mode unchanged
3. Voice (LLM)           → sees conversation, chosen facts, the mode, and ONLY the raise guidance
                           that render_raise_guidance() produces (prompts/voice.md); gets the recall tool
                           only when the director set use_recall (decision 0020)
4. After the turn        → record_observation(episode) in the background;
                           record_response() for the reaction the director labeled
```

- **Held beliefs are never in the voice prompt.** That is how belief/speech separation is enforced in practice. Never add an "everything we know" section to the voice prompt.
- **The voice never sees enums or ids.** Code turns structure into plain language: confidence becomes how hedged the wording is, and sensitivity becomes how gently to approach the topic.
- **At most one belief is raised per turn** in the prototype.
- The director can run on a smaller, faster model; the voice needs the better writer.
- Log the DirectorDecision, including what was held and why, for every turn. The evals and the study both rely on it.

## 5. Stack and conventions

- **Backend:** Python with FastAPI. **ORM:** SQLModel or SQLAlchemy.
- **Storage:** **SQLite, one database file per participant.** Deleting a participant's data means deleting their file, and exporting means copying it. Keep the real schemas; store nested structures in JSON columns. The ORM keeps a later move to Postgres cheap. Do not add Postgres or pgvector for the prototype.
- **Retrieval:** keep it naive (filters, or put everything in the context window). Do not optimize it.
- **LLM:** Claude API, called through a single wrapper module.
- **Frontend:** a thin React or Next.js chat UI, a beliefs view and a settings page.
- **Scheduling:** APScheduler, for check-ins and nightly reflection.
- **Time:** all code reads the current time from the **simulated clock** (`src/clock.py`). Never call `datetime.now()` directly, and never use the database's own clock (`CURRENT_TIMESTAMP` or `now()`). Tests move the clock forward to check how behavior changes over time.
- **Prompts** live in versioned files under `prompts/`, never inline in code. Each prompt has eval cases in `evals/`.
- **Deployment:** a single VM or a host with a persistent volume. Do not use serverless hosting, because SQLite needs a persistent disk.

### Suggested layout

```
src/
  contract.py        # frozen interface types
  clock.py           # simulated clock
  llm.py             # Claude API wrapper
  understanding/     # Person A: models, pipeline, revision, agenda, reflection, retrieval
  interaction/       # Person B: director (mode + disclosure), voice, repair, check-ins, prefs
  api/               # FastAPI routes
  study/             # consent, logging, ratings, export/delete
web/                 # frontend
prompts/             # versioned prompt files
evals/               # golden transcripts + expected outcomes
tests/fixtures/      # stub user models, 3 synthetic personas
sim/                 # persona simulator (agent plays the user over simulated days)
demos/               # runnable demos (pipeline parts, the week demo, the real-API check); not imported by the app
```

## 6. Prototype scope

**Must be finished and tested:**
1. The core loop, end to end: chat → observation → Layer 2 hypothesis → surface or hold → response.
2. The disclosure layer as real logic, tested against scenarios:
   - A sensitive hypothesis with low confidence is held back.
   - Mirror doesn't raise the same thing twice.
   - A rejected hypothesis is not raised again right away.
   - Interaction preferences change what Mirror says, but not what it believes.
3. Feedback as evidence: a rejection lowers confidence and updates the basis, and the item stays.
4. Shared-context recall: people, events and recent things the user said.
5. One proactive behavior: scheduled check-ins driven by the agenda.
6. A repair flow for wrong reads ("that's not right").
7. Study infrastructure: consent, data export and deletion, a crisis guardrail that points the user to real resources, interaction logging and in-the-moment ratings.

**Can be rough:** the beliefs view (a read-only list with a "this is wrong" button), interaction preferences (2–3 settings), agenda modes (only time-bounded and persistent), reflection (a manual trigger is fine).

**Do not build now:** Layer 3 narrative memory, the self-reflection meta layer, any use of sensitivity trajectory, conditional triggers, notifications outside the app, mobile, auth beyond the basics, multi-tenancy, scaling, local-first storage, polished UI, retrieval tuning.

**Priority rule:** a mediocre user model behind an excellent disclosure layer beats the reverse.

## 7. Testing

- **Deterministic code** (schemas, state changes, scheduling): unit tests with pytest.
- **LLM judgments** (hypothesis generation, disclosure, repair): golden transcripts in `evals/`, each with an expected outcome. Rerun them whenever a prompt changes. Most of the testing effort goes here.
- **Behavior over time:** run the persona simulator on the simulated clock for about 2 simulated weeks per persona.
- **Contract tests in both directions:** the interaction side against the stub, and the understanding side against the contract.

## 8. Ownership

- **Person A, understanding (belief):** `src/understanding/`, retrieval, and the migrations for the understanding tables and the shared `participant` table.
- **Person B, interaction (speech):** `src/interaction/`, `web/`, `src/study/`, and the migrations for the interaction tables and the study registry.
- Neither side reads or writes the other's tables directly. Everything that crosses goes through the contract (decision 0016).

### Working as Person A or Person B

This file is shared. Who is working, and what is waiting for them, comes from three places:
- **`CLAUDE.local.md`** (git-ignored, one per checkout) holds `Role: A` or `Role: B` and the owner's name. Make it by copying `CLAUDE.local.md.example`.
- **`src/understanding/CLAUDE.md`** and **`src/interaction/CLAUDE.md`** name each area's owner. They load when work touches that directory.
- **A startup hook** (`.claude/hooks/pending.py`) lists the decisions and requests waiting for this session's owner and for the other person.

Rules that follow from this:
- Code is written only in the session owner's own area. When a task needs a change in the other person's area, or in `src/contract.py`, the change is written up as a line in `docs/requests.md` addressed to that person, and the session continues with its own part.
- A new design decision is recorded in `docs/decisions/` with `**Status:** proposed, needs Person A's sign-off` (or `Person B's`, or `both`). That wording is what the startup hook looks for. A proposed decision is not treated as settled.
- When a request is done or a decision is accepted, the line in `docs/requests.md` is ticked and moved to Done, or the decision's status is changed to `accepted`.
- Shared areas (`src/clock.py`, fixtures, `sim/`, docs) can be edited by either person; `CODEOWNERS` asks for the other person's review where it matters.
- **Shared:** `src/contract.py`, `src/clock.py`, fixtures, the simulator.
- Each person reviews the other's **prompts**. Agents should write the scaffolding and leave judgment-heavy prompts for a human to review.

## 9. Safety

Mirror is non-clinical. If a user shows signs of crisis or self-harm, Mirror stops interpreting, responds supportively and points them to real crisis resources. Do not store crisis content as Layer 2 hypotheses. Participants' data stays in their own database file and is deleted when they ask.
