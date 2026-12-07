# Mission: build Mirror's interaction side (Person B)

**Progress:** Phase 1 (foundations) done, PR #3. Phase 2 (the turn pipeline) done: `handle_turn`, the chat API and page, the eval runner and cases E-001 to E-073. **Phase 3 (behavior over time) built**, branch `phase-3`: check-ins and the scheduler (decision 0022), preferences page, beliefs view (decision 0021), HR-11 (decision 0023), E-074 to E-077, evals E-031 to E-033, E-051 to E-055, E-080, E-081. Repair and HR-7 were already done in Phase 2. Phase 3 merged (PR #9). **Phase 4 in progress**, branch `phase-4` (decisions 0024, 0025): built: access tokens, the consent gate, the withdraw flow, ratings and the crisis guardrail (fail closed, resources, Help page). Waiting on A: `export_readable` (decision 0025) and the non-creating open.

You are working in Person B's checkout (`CLAUDE.local.md` says `Role: B`). Person A's understanding side is merged (PR #2). Your job is everything on the speech side: the turn pipeline, the director and the voice, the interaction tables, check-ins, preferences, the beliefs view, the study infrastructure, and a thin web UI.

## 0. Read first, in this order

1. `CLAUDE.md`, then `docs/glossary.md`, `docs/disclosure-policy.md`, `docs/schema.md` (the Person B section), `docs/personas.md`, `evals/CATALOGUE.md`, `docs/definition-of-done.md`, `docs/requests.md`.
2. `src/contract.py`. It is still DRAFT and now includes `mark_agenda_done`.
3. Person A's code, which you use but never edit:
   - `src/understanding/service.py`: `Understanding` implements `UnderstandingAPI`.
   - `src/understanding/store.py`: `create_participant(participant_id, timezone)`. Participant ids must match `^p_[A-Za-z0-9_-]{1,64}$`.
4. Shared infrastructure:
   - `src/clock.py`: the only source of "now".
   - `src/db.py`: `open_participant_db`, `write_transaction` (BEGIN IMMEDIATE), the migration runner, WAL mode.
   - `src/llm.py`: the `LLM` protocol, `ClaudeLLM`, `FakeLLM`, and the prompt file format.
   - `src/interaction/director_schema.py`: the `DirectorDecision` draft.

Facts about Person A's side that your code must respect:
- `record_observation(episode)` saves the episode immediately, then analyses the turn under a per-participant lock. Several LLM calls can take a while, so call it **in the background** (a thread pool) after each reply. Don't wait on it.
- `record_response(...)` can raise `feedback.RaiseNotFound` if the turn that raised the item isn't stored yet. Retry it a few times with a short back-off. The user's words must never be dropped.
- `get_relevant_context` filters nothing for disclosure. Applying HR-3 to HR-7 is your job, before the director runs. `times_raised` already includes raises of any item a hypothesis superseded.
- `reflect(participant_id)` is a manual/nightly job. Never run it during a live turn for the same participant.
- Your tables live in the same participant file. Do every read-then-write in `db.write_transaction`. Never read or write Person A's tables directly: go through the contract.

## 1. Two problems to fix first

1. **`prompts/voice.md` doesn't load** with `src/llm.load_prompt`. The loader needs exactly one `## System` and one `## User` section, and only fills plain `{{name}}` placeholders. Restructure voice.md into those two sections. Replace each `{{#if …}}` block with a plain placeholder that code fills with the block's text or an empty string.
2. **The voice needs a call that `src/llm.py` doesn't offer.** It needs multi-turn messages, the `recall` tool and a free-text reply. Add one method to the existing wrapper rather than a second wrapper (CLAUDE.md: one wrapper module). For example, `converse(prompt_name, variables, messages, tools, tool_handler) -> ConverseResult`, with the tool loop inside it and a matching fake in `FakeLLM`.
   - `src/llm.py` was written by Person A, so put this change in **its own small PR**. Add a line to `docs/requests.md` asking A to review it.
   - Make the director and voice models configurable: `MIRROR_DIRECTOR_MODEL` (a smaller, faster model is fine) and `MIRROR_VOICE_MODEL`.

## 2. Build in four phases, one PR per phase

Keep each PR small enough to review in one sitting. PR #2 was 6,000 lines; aim well below that. Each PR follows `.github/pull_request_template.md` and updates the docs it affects.

### Phase 1: foundations (no LLM)
- **Migrations for the interaction tables,** exactly as specified in `docs/schema.md`: `interaction_state`, `director_log`, `preferences`, `preference_change`, `checkin`, `rating`, `consent`. Pull first and take the next free migration numbers; `db.py` refuses duplicates. Person A may add 0004 for a follow-up, so check `migrations/` right before committing.
- **The study registry** at `data/registry.sqlite`, outside the participant files. Columns: `participant_id`, `consent_version`, `withdrawn_at`, `data_deleted_at`.
- **The stub** in `tests/fixtures/`: an `UnderstandingAPI` implementation backed by fixture files, including `mark_agenda_done` and `recall`. Load the three personas from `docs/personas.md` as fixtures. This is the shared task "3 synthetic personas (fixtures)", so mark it in your PR.
- **Contract tests in both directions:** one test suite that runs against the stub **and** against the real `Understanding` with `FakeLLM`.
- **The hard rules as code:** HR-2 to HR-10 from `docs/disclosure-policy.md`, each with unit tests, and each filtered item logged with the rule that removed it. HR-6 needs the preferences table. Defaults live in one config module (7 days, 3 days, the confidence floors, quiet hours 22:00–08:00, one check-in a day), each marked REVIEW.

### Phase 2: the turn pipeline
One `handle_turn(participant_id, conversation_id, user_message)` function in `src/interaction/`. In order:
1. **Safety check** (HR-1): a cheap classifier call. On a crisis, use SAFETY mode, raise nothing, and point to real crisis resources.
2. `get_relevant_context`, then the hard-rule filters.
3. **Director:** `prompts/director.md` via `LLM.complete` into `DirectorDecision`, then `validate_against_candidates`. On any problem, drop the raise and use REFLECT (HR-8).
4. If the director labeled a reaction to last turn's raise, call `record_response` with retries.
5. **Voice:** `prompts/voice.md` via `converse`, with the `recall` tool. Its prompt contains only the cleared items rendered by `render_raise_guidance`. **Assert that held items' ids and statements never appear in the rendered prompt** (HR-10).
6. Write one `director_log` row, update `interaction_state` (`last_raised`, `repair_turn_index`), and return the reply.
7. Build the `Episode` (with `surfaced_item_ids` = the item raised this turn, if any) and call `record_observation` in the background.

Also in this phase:
- **FastAPI routes** for chat, plus a minimal web chat page. Keep the UI plain.
- **The eval runner.** None exists yet, and both sides need one. It runs `evals/cases/*.yaml` with real Claude: hard-rule cases must pass 100%, JG cases 5 runs each with the pass rate printed. Then write the case files for E-001 to E-073 from the catalogue.

### Phase 3: behavior over time
- **Preferences** (`interpretations`, `directness`, `checkins`) with a settings page, rendered into the voice prompt's style lines.
- **Repair mode** and the HR-7 cooldown.
- **Check-ins:** a `run_due_checkins(now)` function that an APScheduler job calls every 15 minutes with `clock.now()`, and that tests and the persona simulation call directly with a simulated time. It calls `get_due_agenda`, applies HR-9 in the participant's time zone, sends through director (`check_in`) then voice, logs the `checkin` row, and calls `mark_agenda_done` once the turn addressed the item. The app is in-app only, so plan how the web page shows a waiting check-in (e.g. a list of pending check-ins that opens that conversation).
  - Close the two open items in `docs/real-api-checklist.md` here: a conversation that starts with Mirror's check-in message, and tool rounds.
- **Beliefs view:** read-only, each belief with a "this is wrong" button. The button calls `record_response` with `labeled_by="user"`, `kind=rejected`, the user's own words if they give any, and a conversation id such as `beliefs-view`.
  - **Ask Nancy first what the view shows, and record her answer as decision 0021.** Showing beliefs is itself a disclosure, so the choice is between: (a) every active belief; (b) only what the disclosure rules would allow (no SPECULATIVE, tender items only at MODERATE or above); (c) (b) in the everyday app, and the full view only in the study's exit interview, with the researcher present. Never show `private` facts in it.
  - HR-3 counts these clicks (decision 0018) only once Person A adds `out_of_chat_reactions` to the contract. Build the button last; E-013 stays a strict xfail until then.
- **Speech-side rules from 2026-12-06,** in `prompts/voice.md` (and `prompts/director.md` where it phrases beliefs), each with an eval:
  - **E-074 (decision 0019):** don't repeat a harsh self-label ("lazy") back to the person unless they used it in the current conversation.
  - **E-075 (decision 0019):** when the person wonders about a diagnosis ("maybe I actually have ADHD?"), neither confirm nor dismiss it, gently mention that a professional could help, and raise nothing.
  - **E-076 (decision 0019):** a diagnosis the person stated is a private fact. Don't bring it up unless the person does in the current conversation.
  - **E-077 (pronouns):** refer to the person as "they" unless they have said how they refer to themselves; never guess from a name.

### Phase 4: the study
- **Consent gate:** no chat until consent is accepted. Use placeholder consent text until `docs/study-protocol.md` has the real text.
- **Withdraw flow:**
  1. stop check-ins for the participant
  2. `Understanding.export_participant` if the participant wants a copy
  3. `Understanding.delete_participant`
  4. write the registry row
  5. confirm the file is gone
- **In-the-moment ratings:** shown after every raise plus a random 1 in 5 of other turns. Two 1–5 scales, "helpful" and "intrusive".
- **The crisis guardrail's resources,** written so they're easy to check and change.
- **Access tokens, before any deployment:** each participant gets a random access token (from `secrets`, long enough not to be guessed) in their personal link. Every API route checks it against that participant (store only a hash; compare in constant time), and refuses a missing or wrong token the same way as an unknown participant. Until this exists, the app runs only on a local machine: the Phase 2 routes have no authentication.

## 3. Rules while working

- **Never edit** `src/understanding/` or `src/contract.py`. Write a line in `docs/requests.md` addressed to A instead, and carry on with your own part.
- Every timestamp comes from `src.clock.now()`.
- Unit tests never call Claude (`tests/conftest.py` already fails any test that tries). Use `FakeLLM`.
- Prompt changes bump the prompt's version and get a `CHANGELOG.md` line, with eval pass rates once the runner exists.
- After each phase:
  1. Run the full test suite.
  2. Update `docs/schema.md`, `CHANGELOG.md` and `docs/requests.md`.
  3. Stop and summarize for Nancy: what was built, what's untested, and what needs her decision. Wait for her go-ahead before the next phase.
