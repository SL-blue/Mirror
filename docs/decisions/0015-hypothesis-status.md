# 0015 · Hypothesis status is lifecycle, not strength

- **Date:** 2026-12-03
- **Status:** **proposed, needs Person A's sign-off**
- **Decided by:** (pending)

## Context
The original Layer 2 schema had `status: actively_held | tentatively_held | retracted | superseded`. `tentatively_held` overlaps with low confidence (1–2), so two fields half-described "how strongly Mirror believes this." The processing cycle (observation → hypothesis → evaluation → …) also has a state the schema didn't name: generated but not yet evaluated.

## Decision
- **Confidence** expresses strength. **Status** expresses lifecycle only.
- `status` is one of `proposed | active | superseded | retracted`. `tentatively_held` is dropped.
- Only `active` items are returned by `get_relevant_context`.
- `active → retracted` happens only in reflection, and needs counter-evidence beyond the user's say-so. A single rejection lowers confidence; it never changes status.
- New hypotheses are checked against `retracted` items, so the same wrong idea isn't formed again without new evidence.

The full transition table is in `docs/schema.md`.

## Why
- It applies the two-concepts rule: one field per concept.
- It makes "feedback is evidence, not a verdict" enforceable and testable (U-008).
- The retrieval rule is simple: only active items.
- Alternative rejected: keeping `tentatively_held` as derived from confidence. That would be a stored copy of something already known, which can drift out of sync.

## Consequences
- The evaluation step must exist as its own step, which moves items from `proposed` to `active`.
- Reflection is the only place that retracts or reactivates items.
- Adds understanding-side eval U-008.
