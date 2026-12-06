"""Reads the repo's .env file into the environment, once. Variables already set in the shell win.

See .env.example for the variables Mirror uses. Never commit .env.
"""

from __future__ import annotations

import os
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
_loaded = False


def load_dotenv(path: Path = ENV_FILE) -> None:
    """Minimal reader: KEY=VALUE lines, # comments, optional quotes."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            value = value.strip().strip('"').strip("'")
            if value:                                  # an empty KEY= line leaves the variable unset
                os.environ.setdefault(key.strip(), value)


def get(name: str, default: str | None = None) -> str | None:
    load_dotenv()
    return os.environ.get(name) or default
