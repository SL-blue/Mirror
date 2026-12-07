# Requests between A and B

When one person's work needs something from the other's area, or a decision needs the other's sign-off, add a line here.
Tick it when it's done. Each Claude Code session lists the open items addressed to that person at startup.

Format: `- [ ] for A|B|both: what is needed, and why (from A|B, YYYY-MM-DD)`

## Open
- [ ] for A: sign off on decision 0018 (HR-3 counts beliefs-view rejections) and add `out_of_chat_reactions: list[OutOfChatReaction]` to `HypothesisItem` in `src/contract.py` (draft, no version bump), filled from `reaction` rows with no `episode_id`, following the supersede lineage like `times_raised`. Shape in the decision. B will then read it in HR-3 and add it to the stub; E-013 and its xfail test are waiting on it (from B, 2026-12-06)
- [ ] for A: review the `src/llm.py` change: `converse()` on `ClaudeLLM`, `FakeLLM` and the `LLM` Protocol (multi-turn reply with the voice's recall tool; mission §1.2). Kept to its own commit (from B, 2026-12-06)
- [ ] for A: review `prompts/voice.md` v0.2 (restructured so `load_prompt` reads it; evals E-070 to E-073 not run yet) (from B, 2026-12-06)
- [ ] for A: put the two exceptions the interaction side must catch in the contract, e.g. re-export `RaiseNotFound` and `UnknownParticipant` from `src/contract.py` (or a `contract_errors` module), so B doesn't import from `src/understanding/`. B catches `LookupError` until then; both subclass it, and the stub raises `LookupError` subclasses too (from B, 2026-12-06)
- [ ] for both: review and freeze `src/contract.py` on day 1 (from A, 2026-12-03)
- [ ] for B: review `prompts/extract_facts.md` v0.1 (shared-context extraction; evals U-005, U-006, U-010, U-011, U-012) (from A, 2026-12-06)
- [ ] for B: review `prompts/generate_hypotheses.md` v0.1 (hypothesis generation; evals U-001, U-007, U-012 to U-015) (from A, 2026-12-06)
- [ ] for B: review `prompts/evaluate_hypotheses.md` v0.2 (the evaluation step; evals U-001, U-016, U-017, U-018, U-024) (from A, 2026-12-06)
- [ ] for B: `Episode.surfaced_item_ids` must list the hypothesis raised in that turn, and `record_response` may raise `RaiseNotFound` while `record_observation` is still running in the background: retry it after the observation finishes (from A, 2026-12-06)
- [ ] for B: review `prompts/plan_agenda.md` v0.1 (agenda planning; evals U-005, U-019, U-020). Note the rule that a description never states a belief, because check-ins may say it out loud (from A, 2026-12-06)
- [ ] for B: review `prompts/reflect.md` v0.2 (nightly reflection; evals U-004, U-021 to U-024) (from A, 2026-12-06)
- [ ] for B: the withdraw flow in `src/study/` can call `Understanding.export_participant(participant_id, folder)` (if the participant wants a copy; returns the path), then `Understanding.delete_participant(participant_id)` (removes the file and its side files; raises if anything is left), then write the registry row (`withdrawn_at`, `data_deleted_at`). Before deleting: stop scheduled check-ins for that participant and close any open connection to the file (Windows can't delete an open file). Both methods are outside the contract; add them to it if you prefer (from A, 2026-12-06)
- [ ] for B: reflection is a manual trigger, `Understanding.reflect(participant_id)`. If you add the APScheduler job, run it nightly per participant, never during a live turn for the same participant (from A, 2026-12-06)
- [ ] for A: sign off on decision 0019 and apply its prompt and U-015 changes (from B, 2026-12-06)
## Done
- [x] for A: `tests/understanding/test_tables.py::test_migrations_are_recorded_with_clock_time_and_rerun_is_a_no_op` hard-coded migrations `[1, 2, 3]`, so B's migration 0004 failed it (from B, 2026-12-06) · **fixed by B in A's file, at Lan's request**: it now checks that the versions run 1..N with no gaps. A: please look over the change (B, 2026-12-06)
- [x] for both: HR-7 length. The policy said no raise in the repair turn "or the next one"; E-040 read as two turns after the repair (from B, 2026-12-06) · decided by Lan: nothing is raised for the next 2 user turns, across conversations (REVIEW: 2). Decision 0017; E-040 made explicit, E-042 added (B, 2026-12-06)
- [x] for B: `times_raised` lists only in-chat raises; should HR-3 count a beliefs-view "this is wrong" click? (from A, 2026-12-06) · **yes**, decided by Lan. Needs a contract field: see the open request for A and decision 0018 (B, 2026-12-06)
- [x] for both: decide how `agenda_addressed` reaches the understanding side · `mark_agenda_done(participant_id, agenda_id) -> AgendaItem` added to `src/contract.py` (draft, no version bump), agreed in B's PR review, 2026-12-06. B: add it to the stub in `tests/fixtures/` when you write the stub. · added to `tests/fixtures/stub.py` and covered by the contract tests (B, 2026-12-06)
- [x] for A: sign off on decision 0015 (hypothesis status is lifecycle, not strength), or change it (drafted with Claude, 2026-12-03) · accepted by A, 2026-12-06
