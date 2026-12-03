# Changelog

Newest entries first. Log every contract version, prompt version (**with its eval pass rates**) and schema migration, so that when behavior changes you can find what caused it.

Format: `YYYY-MM-DD · area · change · (who) · eval results if relevant`

## 2026-12-03
- schema · interaction tables specified (`interaction_state`, `director_log`, `preferences` + `preference_change`, `checkin`, `rating`, `consent`, study registry) · (B to implement)
- schema · hypothesis `status` → `proposed / active / superseded / retracted` · decision 0015, **proposed, needs A's sign-off** · adds evals U-008, U-009
- process · each person writes migrations for their own tables · decision 0016
- docs · glossary, confidence and sensitivity anchors, disclosure policy, personas, eval catalogue, schema skeleton, definition of done (draft) · (drafted with Claude; to review)
- contract · v1 **draft**: adds `Sensitivity` {description, types, trajectory}, the `private` flag, `recall()` and `EpisodeSnippet` · (to review before freezing)
- prompts · director v0.1, voice v0.1 · no evals run yet
