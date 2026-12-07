# 0020 · The voice gets the recall tool only when the director says the person refers to the past

- **Date:** 2026-12-06
- **Status:** accepted
- **Decided by:** B (Lan)

## Context
The first real eval run (Phase 2) failed E-072 in 5 of 5 runs. With nothing raised, the voice called `recall` on its own, got the person's earlier words ("I'm just lazy", a late-night side project) and, together with the facts in its prompt, described the very pattern the director had held (GT-1.1). Facts and recall let the voice rebuild an interpretation that never passed the disclosure layer, which breaks the separation between belief and speech in practice.

## Decision
- `DirectorDecision` gets `use_recall: bool = False`. The director sets it to true only when the person refers to something from before that isn't in this conversation (`prompts/director.md` v0.2).
- The pipeline offers the voice the recall tool only when `use_recall` is true, and never in SAFETY mode (`src/interaction/turn.py`). The voice prompt says which case it is in (`recall_block`).
- `prompts/voice.md` v0.3: with no idea to raise, the voice responds only to what was said in this conversation, never connects it to recall results, facts or earlier remarks to describe a pattern, habit or motive, and uses recall results only to answer what was asked.

## Why
- Gating the tool removes the path in code; the prompt rule covers the facts and recall results the voice still sees. Both together, since prompts alone fail sometimes.
- Rejected: dropping facts from the voice prompt (natural recall of plain facts is a prototype goal); filtering recall results against held statements only (the voice built the pattern from raw words that resemble no held statement).

## Consequences
- A turn where the director misses a reference to the past answers without looking it up; the voice says plainly it doesn't have that in front of it. E-070 and E-071 measure this.
- `director_log.decision.use_recall` records the choice for the study. CLAUDE.md section 4 (step 3) and `docs/disclosure-policy.md` (HR-10) describe it.
