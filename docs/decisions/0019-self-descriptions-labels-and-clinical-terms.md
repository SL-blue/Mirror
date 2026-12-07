# 0019 · Beliefs may quote harsh self-descriptions; Mirror makes no evaluative or clinical labels

- **Date:** 2026-12-06
- **Status:** accepted (Person A signed off, 2026-12-06)
- **Decided by:** B proposes; A owns the prompts it changes

## Context
The first real-API run (`demos.real_run`, 2026-12-06) produced the hypothesis "Tends to call themselves lazy when they miss a session they had planned…". Check U-015 flagged it, because the rule in `reflect.md` (and the check) bans words like "lazy" anywhere in a statement.

That rule mixes up three different things. One of them is the kind of belief Mirror exists to form: Sam really did call himself lazy, and noticing that he is hard on himself is useful. Making beliefs "polite" would also put a speech concern into the belief layer, which goes against principle 1 (belief and speech are separate).

## Decision
A hypothesis statement or basis may contain:

| | Allowed? | Example |
|---|---|---|
| **The person's own words about themselves, in quotes and attributed to them** | Yes | Calls himself "lazy" when he misses an evening session after work. |
| **Mirror's own evaluative label** (a value judgment, not an observation) | No: describe what the person does instead | ~~Is lazy.~~ → Skips evening sessions after long workdays. |
| **Clinical or diagnostic labels**, whether Mirror's own or quoted as a conclusion | Never as a claim about the person | ~~Is depressed. Has ADHD. Has low self-esteem.~~ |

A person's own clinical self-description ("my ADHD makes mornings hard") may be quoted as their words, but Mirror never adopts it as its own conclusion. Health details also follow the `private` flag.

**How it's said is the speech side's job.** The voice does not repeat a harsh self-label back to the person unless they use it first in the current conversation. Framing and tenderness are handled by the director and `render_raise_guidance`, not by rewording beliefs.

## Why
- **Belief follows evidence** (principles 1 and 5). An accurate observation of how someone talks about themselves is evidence about them; softening it in the belief layer would lose information.
- **An evaluative label isn't an observation.** "Is lazy" can't be supported or contradicted by evidence the way "skips evening sessions after long workdays" can, so it doesn't fit "confidence measures how well the evidence supports the claim".
- **Mirror is non-clinical** (CLAUDE.md, section 1). Diagnosing is outside what it may conclude, however politely it's worded.
- **Rejected:** banning the words outright. It removes useful, accurate beliefs, and a word match can't tell a quote from a judgment.
- **Rejected:** making beliefs polite. That's speech, and it belongs in the voice.

## Consequences
- **A:** in `prompts/generate_hypotheses.md` and `prompts/reflect.md`, replace the "no judgmental or clinical words" rule with the three rows above, then bump both prompt versions.
- **A:** change check U-015 (and the same check in `demos/real_run.py`) so it passes when a flagged word appears only inside quotes attributed to the person, and fails on any unquoted evaluative label or any clinical term used as a claim.
- **B:** in `prompts/voice.md`, add the rule against echoing harsh self-labels, and add an eval (E-074): a raised idea quotes the person's word "lazy", and the reply doesn't use it unless the person did in this conversation.
- **Both:** add "evaluative label" and "clinical label" to `docs/glossary.md`, and mention the rule in `docs/confidence-and-sensitivity.md`.

## Applied (A, 2026-12-06)
- `prompts/generate_hypotheses.md` v0.2 and `prompts/reflect.md` v0.3 carry the three rules.
- One tightening for hypotheses: a clinical term never appears in a statement, **not even quoted**. If the person wonders about a diagnosis, the statement may say they worry something is wrong with them, without naming the condition. Their own words stay in the episode log.
- U-015 now passes quoted self-descriptions: evaluative words fail only outside double quotes; clinical words fail anywhere. The same check is in `demos/real_run.py` (`wording_problem`).
- Not echoing a harsh word back to the person stays with the voice (B).
- PR #7 review (B, agreed by A): the prompts ask for double quotation marks; "weak" counts only as "is weak". A diagnosis the person states is a private fact in their own words (`extract_facts` v0.2), never a hypothesis. A casual figure of speech ("I'm so OCD about…") gets no worry hypothesis, only the behaviour or nothing. A genuine worry about one's mental health may be noted without naming the condition, always private and tender. Eval U-027.
- Speech half (B): when someone wonders about a diagnosis, Mirror neither confirms nor dismisses it, and gently mentions professional help.
