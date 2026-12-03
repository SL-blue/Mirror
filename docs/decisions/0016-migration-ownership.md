# 0016 · Each person writes the migrations for their own tables

- **Date:** 2026-12-03
- **Status:** accepted
- **Decided by:** both

## Context
CLAUDE.md first gave all schemas and migrations to Person A. The interaction side needs its own tables (`interaction_state`, `director_log`, `preferences`, `checkin`, `rating`, `consent`, and the study registry), and routing each one through Person A would make B wait on A.

## Decision
- Person A writes the migrations for the understanding tables and for the shared `participant` table (on day 1).
- Person B writes the migrations for the interaction tables and the study registry.
- Both follow `docs/schema.md` and update it in the same commit as the migration.

## Why
Each person owns the tables their code writes, so neither blocks the other. The tables don't overlap: the halves connect only through the contract, never through each other's tables.

## Consequences
- Neither person's code reads or writes the other's tables directly. Anything that needs to cross goes through the contract.
- Migration files are kept in one shared sequence (e.g. `migrations/0001_…`), so pull often to avoid number clashes.
