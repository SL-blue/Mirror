# src/understanding: owned by Person A

This directory is the belief side: episodes, shared facts, hypotheses, revisions, reactions, the agenda, reflection and retrieval.
Its only public surface is the `UnderstandingAPI` in `src/contract.py`. Nothing here imports from `src/interaction/`.

- Read `docs/confidence-and-sensitivity.md` before changing how items are labeled or revised.
- Hypothesis status follows decision 0015 (accepted 2026-12-06): only `active` items are returned; a rejection never changes status.
- Each change to the stored shape needs a migration and an update to `docs/schema.md` in the same commit.
