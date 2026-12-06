# Requests between A and B

When one person's work needs something from the other's area, or a decision needs the other's sign-off, add a line here.
Tick it when it's done. Each Claude Code session lists the open items addressed to that person at startup.

Format: `- [ ] for A|B|both: what is needed, and why (from A|B, YYYY-MM-DD)`

## Open
- [ ] for both: decide how `agenda_addressed` reaches the understanding side, before freezing the contract. **A proposes** adding `mark_agenda_done(participant_id: str, agenda_id: str) -> AgendaItem` to `UnderstandingAPI` (CONTRACT_VERSION + 1). It is already built as `Understanding.mark_agenda_done`: a time-bounded item becomes done; a persistent item stays open and its next review moves forward. B calls it after the check-in turn that addressed the item, and adds it to the stub. (from A, 2026-12-03; proposal 2026-12-06)
- [ ] for both: review and freeze `src/contract.py` on day 1 (from A, 2026-12-03)
- [ ] for B: review `prompts/extract_facts.md` v0.1 (shared-context extraction; evals U-005, U-006, U-010, U-011, U-012) (from A, 2026-12-06)
- [ ] for B: review `prompts/generate_hypotheses.md` v0.1 (hypothesis generation; evals U-001, U-007, U-012 to U-015) (from A, 2026-12-06)
- [ ] for B: review `prompts/evaluate_hypotheses.md` v0.1 (the evaluation step; evals U-001, U-016, U-017, U-018) (from A, 2026-12-06)
- [ ] for B: `times_raised` lists only in-chat raises; a beliefs-view "this is wrong" click lowers confidence and is in the basis, but not in `times_raised`. If HR-3 (rejected in the last 7 days) should count those clicks, say so and A will add them, or we add a field to the contract (from A, 2026-12-06)
- [ ] for B: `Episode.surfaced_item_ids` must list the hypothesis raised in that turn, and `record_response` may raise `RaiseNotFound` while `record_observation` is still running in the background: retry it after the observation finishes (from A, 2026-12-06)
- [ ] for B: review `prompts/plan_agenda.md` v0.1 (agenda planning; evals U-005, U-019, U-020). Note the rule that a description never states a belief, because check-ins may say it out loud (from A, 2026-12-06)
- [ ] for B: review `prompts/reflect.md` v0.1 (nightly reflection; evals U-004, U-021 to U-023) (from A, 2026-12-06)
- [ ] for B: the withdraw flow in `src/study/` can call `Understanding.export_participant(participant_id, folder)` (if the participant wants a copy; returns the path), then `Understanding.delete_participant(participant_id)` (removes the file and its side files; raises if anything is left), then write the registry row (`withdrawn_at`, `data_deleted_at`). Before deleting: stop scheduled check-ins for that participant and close any open connection to the file (Windows can't delete an open file). Both methods are outside the contract; add them to it if you prefer (from A, 2026-12-06)
- [ ] for B: reflection is a manual trigger, `Understanding.reflect(participant_id)`. If you add the APScheduler job, run it nightly per participant, never during a live turn for the same participant (from A, 2026-12-06)

## Done
- [x] for A: sign off on decision 0015 (hypothesis status is lifecycle, not strength), or change it (drafted with Claude, 2026-12-03) · accepted by A, 2026-12-06
