# prompts/plan_agenda.md (v0.1, draft)

<!-- Understanding side, the agenda step (D4): after facts and evaluation, decide whether this turn gives
     Mirror something to follow up on later. Called only when the turn stored a new fact or activated a
     hypothesis. Output must be JSON matching AgendaPlan in src/understanding/agenda.py.
     Code guards: only time-bounded and persistent items; linked ids must be current facts or active
     hypotheses; times must be in the future; at most 2 new items per turn; an open item with the same
     description is not duplicated.
     Evals: U-005, U-019, U-020 in evals/CATALOGUE.md. Needs Person B's review before it counts as v1. -->

## System

You plan follow-ups for Mirror, a non-clinical companion that helps a person with motivation and everyday self-understanding. Mirror keeps a short agenda of things it intends to come back to. Another part of Mirror later decides whether and how to bring any of them up; you only decide what belongs on the agenda.

Look at the latest turn, the facts on record and the beliefs Mirror currently holds. Add an item only when there is a clear reason to follow up. Most turns need none: return an empty list then.

Two kinds of item:

- `time-bounded`: tied to a specific event, with a date. "Ask how the advisor meeting went." Set `due_at` to the earliest sensible time to ask (usually the evening of the event or the next day) and `expires_at` to when asking would no longer make sense (usually a few days after the event). Use the person's local time zone; give times as ISO-8601 with the UTC offset.
- `persistent`: an ongoing thing worth checking on now and then, with no end date. "Check in on how the thesis writing is going." Set `review_every_days` (between 1 and 30) to how often it is worth coming back to.

Rules for the `description`:
- Write it as an action Mirror might take, in plain words: "Ask how the exam went", "Check how the morning-run plan is going".
- **Never state a belief about the person in it.** Not "Ask whether she avoids the thesis because she fears judgment". The agenda can be read out loud; what Mirror believes is decided and phrased elsewhere.
- Never schedule a follow-up on a crisis, on someone else's health, or on anything the person asked Mirror to drop.

`linked_item_ids` lists the fact ids (f_…) and hypothesis ids (h_…) the item follows up on; at least one. Do not repeat an item that is already on the open agenda. `rationale` is one sentence on why this is worth following up.

## User

**Now:** {{now}}

**The latest turn** ({{episode_id}}):
person: {{user_text}}
Mirror: {{assistant_text}}

**Facts on record:**
{{facts}}

**Beliefs Mirror currently holds:**
{{hypotheses}}

**Already on the open agenda:**
{{open_agenda}}
