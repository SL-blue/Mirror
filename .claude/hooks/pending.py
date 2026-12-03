"""SessionStart hook: tells Claude Code which decisions and requests are waiting, and for whom.
Reads the role from CLAUDE.local.md ("Role: A" or "Role: B"). Prints plain factual text; Claude Code adds it to the session."""
import pathlib, re, sys

root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ".")
role = None
local = root / "CLAUDE.local.md"
if local.exists():
    m = re.search(r"^Role:\s*([AB])\b", local.read_text(encoding="utf-8"), re.M)
    role = m.group(1) if m else None

mine, others = [], []

def sort(item, who):
    who = who.lower()
    if who == "both" or (role and who == role.lower()):
        mine.append(item)
    else:
        others.append(item)

for f in sorted((root / "docs" / "decisions").glob("[0-9]*.md")):
    text = f.read_text(encoding="utf-8")
    status = re.search(r"\*\*Status:\*\*\s*(.+)", text)
    title = text.splitlines()[0].lstrip("# ").strip() if text else f.name
    if status and "proposed" in status.group(1).lower():
        who = re.search(r"needs (?:Person )?(A|B|both)", status.group(1))
        sort(f"Decision {title} is proposed and not yet accepted ({f.name}).", who.group(1) if who else "both")

req = root / "docs" / "requests.md"
if req.exists():
    for line in req.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*- \[ \] for (A|B|both):\s*(.+)", line)
        if m:
            sort(f"Open request: {m.group(2)}", m.group(1))

contract = root / "src" / "contract.py"
if contract.exists() and re.search(r"^STATUS:\s*DRAFT", contract.read_text(encoding="utf-8"), re.M):
    mine.append("src/contract.py is still a DRAFT, so its shapes may change until both people freeze it.")

if role is None:
    print("CLAUDE.local.md has no 'Role: A' or 'Role: B' line, so this session's owner is unknown. "
          "Copy CLAUDE.local.md.example to CLAUDE.local.md and set the role.")
lines = []
if mine:
    lines.append(f"Waiting on this session's owner (Person {role or '?'}):")
    lines += [f"- {x}" for x in mine]
if others:
    lines.append("Waiting on the other person:")
    lines += [f"- {x}" for x in others]
if lines:
    print("\n".join(lines))
sys.exit(0)
