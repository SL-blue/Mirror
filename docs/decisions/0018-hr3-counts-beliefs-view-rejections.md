# 0018 · HR-3 counts a "this is wrong" click in the beliefs view

- **Date:** 2026-12-06
- **Status:** proposed, needs Person A's sign-off
- **Decided by:** B (the rule); the contract field needs both

## Context
HR-3 removes a hypothesis from the candidates for 7 days after the user rejected or deflected it. The interaction side sees rejections only through `HypothesisItem.times_raised`, which lists in-chat raises. A "this is wrong" click in the beliefs view has no episode: the understanding side stores it as a reaction and lowers confidence, but it isn't in `times_raised`, so HR-3 can't see it (A's question in `docs/requests.md`).

## Decision
Yes: a rejection from the beliefs view counts for HR-3, exactly like an in-chat rejection, for 7 days from the click.

For the interaction side to see it, the contract needs the clicks as **their own field**, not mixed into `times_raised`. Proposal for A, still a DRAFT contract so no version bump:

```python
class OutOfChatReaction(_Model):
    """A reaction the user gave without the item being raised, e.g. "this is wrong" in the beliefs view."""
    kind: ReactionKind
    user_words: str
    at: datetime

class HypothesisItem(_Model):
    ...
    out_of_chat_reactions: list[OutOfChatReaction] = Field(default_factory=list)   # oldest first; follows the supersede lineage like times_raised
```

## Why
- A person who has just told Mirror "this is wrong" in the beliefs view would find it more intrusive to hear the same idea in chat days later than after a chat rejection. They went out of their way to say so.
- A separate field, not entries in `times_raised`: a click isn't a raise. Mixing them would make HR-4 ("not raised again within 3 days") treat a click as a raise, and the raise rate (JG-8) would count raises that never happened (CLAUDE.md principle 7).
- Rejected: the interaction side keeping its own record of clicks, because that duplicates the understanding side's reaction table.

## Consequences
- A adds the field to `src/contract.py`, fills it in `src/understanding/retrieval.py` from `reaction` rows with no `episode_id`, and B adds it to the stub.
- B then reads it in `hard_rules._hr3_recently_rejected`. Until then, `tests/interaction/test_hard_rules.py::test_e013_beliefs_view_rejection_counts_for_hr3` is a strict xfail, and E-013 is blocked.
