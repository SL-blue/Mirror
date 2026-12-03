# Confidence and sensitivity: anchors and examples

The understanding side's LLM, the director and both of you must label these fields the same way. Every label needs to be checkable, so each level has a definition **and** examples. When an item is labeled differently than you would label it, decide which of you is right, then fix this doc or the prompt.

Lines marked **REVIEW:** are drafts for the two of you to confirm.

## Confidence

Confidence measures **how well the evidence supports the claim**. It does not measure how important the claim is, or how sensitive it is.

| Level | Definition | Typical evidence | Hedge used by the voice |
|---|---|---|---|
| **1 · SPECULATIVE** | One weak signal. Other explanations are at least as likely. | A single remark or episode. | "Only a faint hunch. Offer it lightly, as a question." |
| **2 · TENTATIVE** | A few signals pointing the same way, but other explanations are still plausible. | 2–3 episodes, usually in one context. | "You're unsure. Wonder aloud and invite correction." |
| **3 · MODERATE** | A recurring pattern across more than one context or time period. | 3 or more episodes in at least 2 contexts, with no strong counter-evidence. | "You've seen this a few times. Name it, then ask if it fits." |
| **4 · STRONG** | A consistent pattern with few counter-signals, stable over weeks. | Many episodes over 2 or more weeks, and the user has engaged with it rather than deflected. | "You've seen this consistently. Say it plainly, open to being wrong." |
| **5 · ESTABLISHED** | Repeatedly confirmed, including by how the user responds over time. | STRONG, plus the user's own words or behavior repeatedly confirm it. | "Well established between you. Refer to it directly." |

**REVIEW:** the episode counts are rough guides, not thresholds for code to enforce. Adjust them once you see real data.

### Rules for moving between levels

- **Up:** one level at a time, and only with new evidence written into the basis.
- **Down:** counter-evidence can drop an item more than one level at once.
- **A user's rejection is evidence, not a verdict.** It usually lowers confidence by one level, and the basis records the reaction with the user's words. Repeated, specific, engaged rejections can lower it further. A **deflection** (changing the subject, a joke) lowers nothing by itself, but it is recorded, because it may say more about the topic's sensitivity than about whether the claim is true.
- **Acceptance** can raise confidence by one level. It is still evidence, not proof: people sometimes agree just to move on.

### Examples

| Item | Level | Basis |
|---|---|---|
| "Might find mornings hard for focused work." | 1 | "Said 'I'm useless before noon' once (ep-12). Could be a single bad day." |
| "Delays starting writing tasks until a deadline is close." | 2 | "Thesis draft and blog post both started within 24h of deadline (ep-14, ep-19). Only seen with writing so far." |
| "Starts tasks once they feel interesting; struggles with tasks that feel obligatory." | 3 | "Seen with thesis, gym plan and tax forms (ep-14, 22, 31). Engaged quickly with the parts she found curious each time. No counter-examples yet." |
| "Gets energy back from short social contact after long solo work." | 4 | "A pattern over 3 weeks across 6 episodes. She brought it up herself once (ep-40)." |
| "Values autonomy over external structure; schedules imposed by others backfire." | 5 | "Consistent for 5 weeks. She confirmed it twice in her own words (ep-28: 'the second someone gives me a schedule I stop'), and her behavior matches." |

## Emotional sensitivity

Sensitivity describes **how raising this topic tends to land for this user**. It is a stable property of the topic for this person, not their mood right now. It is stored as `{description, types[], trajectory}`, or left empty (`None`) when the topic isn't tender.

Two rules:
- **Sensitivity is independent of confidence when labeling, but not when deciding.** Label each one on its own evidence. The disclosure policy then weighs them together.
- **The description says why**, in one sentence about this person: "Ties to her fear of being seen as lazy," not "emotional topic."

### Type tags

| Tag | Meaning | Example |
|---|---|---|
| `unresolved-emotional-territory` | Touches something still raw or unprocessed. | A recent falling-out with a close friend. |
| `self-image-touch` | Touches how the user sees themselves, or wants to be seen. | Procrastination, when she worries it means she's lazy. |
| `relationship-strain` | **REVIEW: proposed.** Touches tension with a specific person in their life. | Recurring arguments with a parent about career choices. |
| `failure-or-shame` | **REVIEW: proposed.** Touches a past failure or something they feel ashamed of. | Dropping out of a program. |
| `values-conflict` | **REVIEW: proposed.** Touches a tension between two things the user cares about. | Ambition versus wanting more rest. |

The first two come from the original schema design; the rest are proposals. Keep the list short. A new tag needs an example that fits none of the existing ones.

### Labeling examples

| Item | Sensitivity |
|---|---|
| "Works best in the afternoon." | None (not a tender topic) |
| "Delays starting writing tasks until a deadline is close." | `self-image-touch`: "She has called herself lazy when talking about this." |
| "Avoids talking about her father's expectations." | `relationship-strain`, `unresolved-emotional-territory`: "She changed the subject twice when he came up." |

## Information sensitivity (`private`)

This is a separate yes/no flag. It doesn't affect whether something is raised; it affects how the content is **stored and shown**.

Set `private: true` when the item or fact:
- contains health details (the user's or anyone else's);
- describes a third party's situation in a way that person might not want shared;
- contains anything identifying, such as full names, workplaces or locations.

What happens to `private` items is defined in `study-protocol.md`: in study logs they are redacted or replaced by their id, they are shown with care in the beliefs view, and recall returns them only to the voice.
