# 0017 · After a repair, nothing is raised for the next 2 user turns, across conversations

- **Date:** 2026-12-06
- **Status:** accepted
- **Decided by:** B

## Context
HR-7 was written two ways. `disclosure-policy.md` said nothing is raised "in that turn or the next one". E-040 said "this turn and the next", counted from the turn after the repair, which reads as two turns after it. The first draft of `interaction_state` stored `repair_turn_index`, a turn number that only means something inside one conversation, so a new conversation quietly ended the block.

## Decision
After a repair turn, nothing is raised for the **next 2 user turns**, in whatever conversation they happen. A new conversation does not end the block. The repair turn itself raises nothing, because a raise needs mode `offer_hypothesis`. A turn Mirror starts itself, such as a check-in opener with no user message, doesn't count. A repair inside the block starts it again. The number 2 is `REPAIR_BLOCK_USER_TURNS` in `src/interaction/policy_config.py`, marked REVIEW.

## Why
- The point of HR-7 is to give the person room after Mirror got them wrong. Opening a new chat a minute later shouldn't cancel that.
- Counting user turns, not time, matches what the person experiences: two chances to talk without being interpreted.
- Rejected: per-conversation turn indices (`repair_turn_index`), which reset with every new conversation. Rejected: a time window, which would let a burst of messages through, or block someone who comes back the next day.

## Consequences
- `interaction_state.repair_turn_index` is replaced by `repair_block_turns_left` (migration 0004, not merged before this change).
- The turn pipeline calls `hard_rules.next_repair_block()` once per turn, after the director's mode is final, and stores the result.
- E-040's setup is now explicit, and E-042 covers a new conversation starting inside the block. Unit tests in `tests/interaction/test_hard_rules.py`.
