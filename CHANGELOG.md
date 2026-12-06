# Changelog

Newest entries first. Log every contract version, prompt version (**with its eval pass rates**) and schema migration, so that when behavior changes you can find what caused it.

Format: `YYYY-MM-DD · area · change · (who) · eval results if relevant`

## 2026-12-06 (B, Phase 1)
- policy · HR-7 changed (decision 0017, Lan): after a repair, nothing is raised for the next **2 user turns, across conversations** (REVIEW: 2, `REPAIR_BLOCK_USER_TURNS`); a check-in opener doesn't count; a repair inside the block restarts it. `interaction_state.repair_turn_index` replaced by `repair_block_turns_left` (migration 0004, unmerged). E-040 made explicit, E-042 added · (B) · unit-tested
- policy · HR-3 will count a beliefs-view "this is wrong" click (decision 0018, **proposed, needs A**: a contract field `out_of_chat_reactions`). E-013 added, blocked; its unit test is a strict xfail · (B)
- tests · A's `test_migrations_are_recorded_with_clock_time_and_rerun_is_a_no_op` checks versions 1..N with no gaps instead of exactly `[1, 2, 3]`, so new migrations don't break it · (B in A's file, at Lan's request; for A's review)
- schema · migration 0004: interaction tables `interaction_state`, `director_log` (append-only, one row per turn), `preferences`, `preference_change` (append-only), `checkin`, `rating` (`trigger` renamed `trigger_kind`), `consent`; no foreign keys into the understanding tables · (B) · unit-tested
- study · registry in `data/registry.sqlite` (`migrations/registry/0001_registry.sql`, `src/study/registry.py`): consent, withdrawal, deletion; outside every participant file; adds `consented_at` · (B) · unit-tested, including deleting the participant file
- interaction · hard rules as code (`src/interaction/hard_rules.py`, values in `policy_config.py`, all REVIEW): HR-3 to HR-7 filters with one logged rule per item, HR-8 fallback to REFLECT plus the `light` framing rule, HR-9 check-in gate in the participant's time zone; HR-2 tested on the schema · (B) · unit tests mirror E-010, E-011, E-012, E-020, E-021, E-022, E-030, E-040, E-050
- interaction · HR-10: `src/interaction/voice_prompt.py` builds the voice prompt from the cleared item only. `find_hr10_leaks(system, user, held, history)` checks held statements in the code-built system and user text only (history may quote an earlier raise or the user's words), and held ids, internal ids and enum labels everywhere, history included. `render_raise_guidance` strips ids from the basis, the angle and the sensitivity description · (B) · unit-tested
- prompts · `voice` v0.2: restructured to one `## System` and one `## User` section with plain placeholders (`raise_block`, `checkin_block`, `facts_block`), so `load_prompt` can read it; history goes in as messages; recall tool defined in code · (B) · **evals not run** (no runner yet) · for A's review
- infra · `src/llm.py`: `converse()` on `ClaudeLLM` and `FakeLLM` (multi-turn, free-text reply, client-side tool loop, max 4 rounds then `tool_choice: none`, failing tools reported to the model as errors) · (B, in A's file) · for A's review · unit-tested with a scripted client
- infra · director and voice models configurable: `MIRROR_DIRECTOR_MODEL` / `_EFFORT` (default effort low), `MIRROR_VOICE_MODEL` / `_EFFORT` (`src/interaction/models.py`) · (B)
- fixtures · the shared task "3 synthetic personas": `tests/fixtures/personas/P1.json`, `P2.json`, `P3.json`; `tests/fixtures/stub.py` (in-memory `UnderstandingAPI`, incl. `mark_agenda_done` and `recall`); `tests/fixtures/seed_real.py` loads a persona into a real participant file through the contract only · (B)
- tests · contract tests in both directions (`tests/contract/`): one suite run against the stub and against the real `Understanding` with `FakeLLM` · (B) · 40 pass (20 per side)

## 2026-12-06
- prompts · `evaluate_hypotheses` v0.2 and `reflect` v0.2: Mirror's own replies are never evidence (PR review, B) · eval U-024 added · **not run yet** · for B's review
- infra · `db.connect`: WAL journal mode and a 10 s busy timeout, since both sides share each file (PR review, B); export reads what is still in the WAL · (A, shared file, for B's review)
- contract · `mark_agenda_done(participant_id, agenda_id) -> AgendaItem` added to `UnderstandingAPI` (still DRAFT, no version bump), agreed in B's PR review · (A + B)
- demo · demos moved out of `src/understanding/` into `demos/` (`python -m demos.pipeline <part>`, `python -m demos.week`); new `python -m demos.real_run`: Sam's week through real Claude with automatic checks, and step failures the app only logs are reported · (A) · 185 unit tests pass (fake LLM; the real run has not been done yet: no API key on this machine)
- understanding · PR review fixes (B): overlapping runs no longer overwrite each other: `db.write_transaction` (BEGIN IMMEDIATE) with a re-read in evaluation, reflection and `record_response`, plus a per-participant lock around analysis, `reflect` and `delete_participant` (episodes are still saved at once; reactions never wait). `times_raised` and reflection's say-so rule follow the `superseded_by` lineage, so a replacement keeps the raise history of what it replaced · (A) · 182 unit tests pass
- understanding · D4 agenda: `get_due_agenda` (time-bounded: due between `due_at` and `expires_at`, then expired; persistent: due when `review_at` passes, then moved forward when addressed); items planned after a turn that stored a fact or activated a hypothesis; `HypothesisItem.agenda_ids` filled with open items; `Understanding.mark_agenda_done` built and proposed for the contract · (A) · U-005 code half unit-tested
- understanding · D4 nightly reflection (`Understanding.reflect`, manual trigger): keep / supersede / retract / reactivate; a retraction needs counter-evidence beyond the user's say-so (raise turns and the reply after them don't count); reactivation needs a turn after the retraction and restarts at TENTATIVE at most; a replacement is capped at MODERATE like any never-raised item (not at the old item's confidence); every change writes revisions with the run id; tidies the agenda · (A) · U-022, U-023 code halves unit-tested
- understanding · D6 `export_participant` (consistent copy via SQLite backup, checked, never overwrites) and `delete_participant` (file and side files removed, confirmed gone) · (A) · for B's withdraw flow (docs/requests.md)
- demo · `python -m src.understanding.week_demo`: one made-up user (Sam, a twice-a-day gym goal), Monday to Friday on the simulated clock with a scripted fake LLM; covered by a test · (A) · 173 unit tests pass (fake LLM; no real-API runs yet)
- prompts · `plan_agenda` v0.1 (draft) · evals U-005, U-019, U-020 · **not run yet** (no eval runner) · for B's review
- prompts · `reflect` v0.1 (draft) · evals U-004, U-021, U-022, U-023 · **not run yet** (no eval runner) · for B's review
- schema · migration 0003: `agenda_item.review_every_days` (persistent items only, 1-90) · (A)
- understanding · a reaction's basis line no longer ends in a doubled period when the user's words end in punctuation · (A)
- understanding · D3 evaluation: after generation, each `proposed` hypothesis becomes `active` (confidence 1-5 + basis citing episodes; new items capped at MODERATE) or `retracted`; every field change writes a `revision` row (`src/understanding/revision.py`) · (A)
- understanding · D3 feedback: `record_response` stores the user's words; rejected -1, accepted +1 (ESTABLISHED needs 2 acceptances), partly adds to the basis only; status never changes, nothing is deleted; `RaiseNotFound` if the raising turn isn't stored yet · (A) · U-002, U-003, U-008 unit-tested
- understanding · D3 retrieval: `get_relevant_context` (active hypotheses with raise history + current facts, no disclosure filtering) and `recall` (facts + user's own words, never hypotheses, never safety turns) · (A) · U-009 unit-tested; contract-signature test added · 136 unit tests pass (fake LLM; no real-API runs yet)
- prompts · `evaluate_hypotheses` v0.1 (draft) · evals U-001, U-016, U-017, U-018 · **not run yet** (no eval runner) · for B's review
- understanding · D2: `record_observation` saves the episode, then extracts shared facts, then proposes hypotheses (`status = proposed`, no confidence; decision 0015); safety turns are never mined; each step's failure is logged without losing the episode · (A) · 83 unit tests pass (fake LLM; no real-API runs yet)
- prompts · `extract_facts` v0.1 (draft) · evals U-005, U-006 (fact half), U-010, U-011, U-012 · **not run yet** (no eval runner) · for B's review
- prompts · `generate_hypotheses` v0.1 (draft) · evals U-001, U-007 (generation half), U-012, U-013, U-014, U-015 · **not run yet** (no eval runner) · for B's review
- infra · `src/llm.py` single Claude wrapper (versioned prompt files, structured outputs, `claude-opus-5-5`, server-side refusal fallback) and `FakeLLM`; tests fail if a real client is created; `src/settings.py` reads `.env`; `.env.example`; `requirements.txt` · (A)
- schema · no migration; `docs/schema.md` documents how hypotheses are born, the retracted check as built, and draft type/category lists (REVIEW) · (A)
- schema · migrations 0001 `participant` (one row per file) and 0002 understanding tables: `episode`, `shared_fact`, `hypothesis`, `revision`, `reaction`, `agenda_item`, with CHECKs and append-only triggers; TODO (A) sections of `docs/schema.md` filled (stability left out; `type`/`category` lists still open) · (A) · 38 unit tests pass
- infra · `src/clock.py` simulated clock (real time + offset, freeze, advance, never backwards) and `src/db.py` migration runner (shared, for B's review) · (A)
- decision · 0015 accepted: hypothesis `status` is lifecycle only (`proposed / active / superseded / retracted`); a rejection lowers confidence, never changes status · (A)

## 2026-12-03
- schema · interaction tables specified (`interaction_state`, `director_log`, `preferences` + `preference_change`, `checkin`, `rating`, `consent`, study registry) · (B to implement)
- schema · hypothesis `status` → `proposed / active / superseded / retracted` · decision 0015, **proposed, needs A's sign-off** · adds evals U-008, U-009
- process · each person writes migrations for their own tables · decision 0016
- docs · glossary, confidence and sensitivity anchors, disclosure policy, personas, eval catalogue, schema skeleton, definition of done (draft) · (drafted with Claude; to review)
- contract · v1 **draft**: adds `Sensitivity` {description, types, trajectory}, the `private` flag, `recall()` and `EpisodeSnippet` · (to review before freezing)
- prompts · director v0.1, voice v0.1 · no evals run yet
