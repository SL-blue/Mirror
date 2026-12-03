## What this changes
<!-- One or two sentences. Link the tracker task if there is one. -->

## Checklist
- [ ] **Contract:** does this touch `src/contract.py`? If yes, the other person must review, and `CONTRACT_VERSION` goes up once the contract is frozen.
- [ ] **Prompts:** does this change a prompt? If yes, I reran its evals and logged the pass rate in `CHANGELOG.md`.
- [ ] **Principles:** nothing here breaks the rules in `CLAUDE.md`, section 2. In particular, no stored visibility flag, and no held items in the voice prompt.
- [ ] **Docs:** I updated every doc this makes wrong (schema, disclosure policy, catalogue, glossary).
- [ ] **Schema:** if the schema changed, there is a migration, a `CHANGELOG.md` line and an update to `docs/schema.md`.
- [ ] **Time:** all new code reads the time from `src/clock.py`.

## How I tested it
<!-- Which unit tests or evals, and their results. See docs/definition-of-done.md. -->
