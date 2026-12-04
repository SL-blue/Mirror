---
paths:
  - "src/contract.py"
---

# The interface contract

`src/contract.py` is shared by Person A and Person B. Its STATUS line says whether it is DRAFT or FROZEN.
A change to it is proposed, not made: it is written up in `docs/requests.md` for the other person, and it needs
both people's agreement. Once FROZEN, every change also raises `CONTRACT_VERSION` and adds a line to `CHANGELOG.md`.
