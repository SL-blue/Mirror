# Glossary

The shared vocabulary for Mirror. Use these words in code, prompts, commits and conversation. If a term is unclear or two words are being used for one thing, fix it here first.

## The two halves

| Term | Meaning |
|---|---|
| **Understanding** (belief side) | Everything that forms, revises and stores what Mirror believes about the user. Owned by Person A. |
| **Interaction** (speech side) | Everything that decides what Mirror says, when and how. Owned by Person B. |
| **Contract** | `src/contract.py`: the only interface between the two halves. Frozen once reviewed; a change needs both people. |
| **Belief / speech separation** | What Mirror believes and what it says are separate decisions. Interaction settings never change beliefs; beliefs never decide on their own what gets said. |

## Memory

| Term | Meaning |
|---|---|
| **Episode** | One recorded conversation turn: what the user said, what Mirror answered, the response mode, and which items were raised. |
| **Shared fact** | A plain fact for natural recall, with no interpretation attached: "her sister Mei is moving to Seattle." It has no confidence level. |
| **Hypothesis** | A Layer 2 interpretive item: Mirror's current belief about the user, e.g. "starts tasks only once they feel interesting." It is always held with a confidence level and a basis. |
| **Basis** | The required note explaining *why* Mirror holds a hypothesis at its confidence level: the evidence, and what counts against it. |
| **Confidence** | A five-level anchored scale (SPECULATIVE → ESTABLISHED). See `confidence-and-sensitivity.md`. |
| **`type`** (of a hypothesis) | Epistemological: what kind of claim it is (pattern, tendency, preference, aversion, aspiration, value, capability…). |
| **`category`** (of a hypothesis) | Organizational: which area of life it concerns (work, study, relationships, health habits…). |
| **Emotional sensitivity** (`sensitivity`) | How raising a topic tends to land for *this* user. A stable property of the topic for this person, stored on the item. |
| **Contextual sensitivity** | How a topic would land *right now*, given the user's state and the conversation. Never stored; the director judges it each turn. |
| **Information sensitivity** (`private`) | How exposed the content is (health details, a third party's situation). It governs logging, export, screens and recall, not whether something is raised. |
| **Trajectory** | Whether a sensitive topic is `easing`, `stable`, `intensifying` or `unclear` for the user. Stored, but not used in the prototype. |
| **Revision** | A recorded change to an item: what changed and what triggered it. Items are revised, never silently overwritten. |
| **Agenda item** | Something Mirror intends to follow up on, e.g. "ask how the interview went." |
| **Lifecycle mode** | How an agenda item ends: `time-bounded` (it expires), `persistent` (it is reviewed periodically), `opportunity-bounded`, `recurrent`. The prototype builds only the first two. |

## Each turn

| Term | Meaning |
|---|---|
| **Candidates** | The items `get_relevant_context` returns for this turn, after the hard-rule filters. |
| **Director** | The LLM call that sees candidates with full metadata and decides the response mode and what may be raised. It never writes the reply. |
| **Voice** | The LLM call that writes the reply. It sees only what the director cleared. |
| **Response mode** | The form of help chosen for a turn: listen, reflect, ask, offer_hypothesis, suggest_action, practical_help, repair, check_in, safety. |
| **Raise** (raised, surfaced) | Bring a hypothesis up to the user in this turn. At most one per turn. |
| **Hold** (held) | Decide not to raise a candidate this turn. It is a normal, good outcome and is logged with a reason. "Held" does **not** mean hidden or deleted. |
| **Framing** | How a raised item is put: `wonder` (a gentle question), `observe` (point to the pattern), `name` (state it, open to correction). |
| **Hedge** | How tentative the wording is. It follows from confidence. |
| **Reaction** | How the user responded to a raised item: accepted, partly, rejected, deflected, ignored, unclear. Always stored with their own words. |
| **Feedback as evidence** | A reaction is evidence the belief pipeline weighs, never a verdict. A rejection can lower confidence, but it never deletes the item. |
| **Repair** | The response mode for acknowledging that Mirror misread the user. |
| **Check-in** | A conversation Mirror starts itself, from a due agenda item. Its first message is the **opener** (mode `check_in`; at most one linked, non-tender belief; decision 0022). |
| **Beliefs view** | The page listing what Mirror believes about the person, with a "this is wrong" button. Everyday: only what the disclosure rules allow; the full view only in the exit interview (decision 0021). Never `private` items. |
| **Recall** | The voice's read-only lookup tool. It searches facts and past episodes, never hypotheses. |

## Testing

| Term | Meaning |
|---|---|
| **Simulated clock** | `src/clock.py`: the only source of "now". Tests move it forward to check behavior over time. |
| **Stub** | A fixture-backed fake of the understanding side. The interaction side develops against it. |
| **Persona** | A synthetic user the simulator plays. Each has a written **ground truth**. See `personas.md`. |
| **Ground truth** | What is actually true about a persona. It is used to judge whether Mirror's beliefs are right. |
| **Eval** | A known-good transcript with an expected outcome, rerun whenever a prompt changes. Listed in `evals/CATALOGUE.md`. |
| **Hard rule / judgment guideline** | The two kinds of disclosure rule. See `disclosure-policy.md`. |
