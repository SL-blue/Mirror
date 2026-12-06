"""Guard tests for the time rule in CLAUDE.md section 5:
all code reads time from src/clock.py, and nothing uses the database's own clock."""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CODE_DIRS = ["src", "sim", "demos"]          # tests may compare against real time
ALLOWED = {ROOT / "src" / "clock.py"}
WALL_CLOCK_CALLS = {("datetime", "now"), ("datetime", "utcnow"), ("datetime", "today"),
                    ("date", "today"), ("time", "time")}
DB_CLOCK = re.compile(r"\b(CURRENT_TIMESTAMP|CURRENT_DATE|CURRENT_TIME)\b|\bnow\s*\(\s*\)|'now'", re.IGNORECASE)


def _files(pattern: str, dirs):
    for d in dirs:
        if (ROOT / d).exists():
            yield from (ROOT / d).rglob(pattern)


def _wall_clock_calls(path: Path) -> list[int]:
    """Line numbers of real calls like datetime.now(); text in docstrings doesn't count."""
    lines = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            owner = node.func.value
            name = owner.attr if isinstance(owner, ast.Attribute) else getattr(owner, "id", None)
            if (name, node.func.attr) in WALL_CLOCK_CALLS:
                lines.append(node.lineno)
    return lines


def test_only_the_clock_reads_wall_time():
    offenders = {str(p.relative_to(ROOT)): lines for p in _files("*.py", CODE_DIRS)
                 if p not in ALLOWED and (lines := _wall_clock_calls(p))}
    assert offenders == {}, f"use src.clock.now() instead: {offenders}"


def test_the_guard_catches_a_real_call(tmp_path):
    f = tmp_path / "x.py"
    f.write_text('"""never call datetime.now()"""\nimport datetime\nt = datetime.datetime.now()\n')
    assert _wall_clock_calls(f) == [3]


def test_migrations_never_use_the_database_clock():
    offenders = []
    for p in _files("*.sql", ["migrations"]):
        sql = re.sub(r"--[^\n]*", "", p.read_text(encoding="utf-8"))   # comments may mention it
        if DB_CLOCK.search(sql):
            offenders.append(p.name)
    assert offenders == [], f"timestamps must come from src/clock.py: {offenders}"
