# 0023 · HR-11: private facts are never offered to the director

- **Date:** 2026-12-06
- **Status:** accepted
- **Decided by:** B (Lan)

## Context
Decision 0019 makes a diagnosis the person states a `private` fact in their own words (`extract_facts` v0.2). The speech half: Mirror doesn't bring it up unless the person does in the current conversation (E-076). Until now the interaction side never read the `private` flag, so the director could pick any private fact for the voice. A prompt rule can't be checked in code; a filter can.

## Decision
**HR-11:** a `SharedFact` with `private = true` is never among the director's candidate facts, in user turns or check-ins. It is logged in `director_log.filtered` with rule `HR-11`. The voice can reach it only through `recall`, which the director offers only when the person refers to something from before (decision 0020). The voice prompt also says not to bring up health details or other people's private matters unless the person does in this conversation.

## Why
- It is checkable, so it is a hard rule rather than a judgment guideline.
- The person still gets natural recall when they ask ("what did I tell you about my diagnosis?").
- Rejected: showing private facts to the director with a note. The director could still pick one, and code couldn't tell whether the person had brought it up.

## Consequences
- Mirror won't bring up a private third-party matter on its own ("how's your dad doing?" when the father's health is private). That is the intended cost.
- `hard_rules.filter_candidates` filters facts for the first time; `docs/disclosure-policy.md` gets HR-11; eval E-076.
