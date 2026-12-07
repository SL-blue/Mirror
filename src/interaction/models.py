"""Which Claude model runs the director and which runs the voice. Person B.

Both go through the single wrapper (src/llm.py). Settings (.env or the shell):
    MIRROR_DIRECTOR_MODEL    default: src.llm.DEFAULT_MODEL. A smaller, faster model is fine here (REVIEW).
    MIRROR_DIRECTOR_EFFORT   default: low (REVIEW: a short classification-style decision)
    MIRROR_VOICE_MODEL       default: src.llm.DEFAULT_MODEL. The voice needs the better writer.
    MIRROR_VOICE_EFFORT      default: medium (REVIEW)
    MIRROR_SAFETY_MODEL      default: the director model. Step 0, a short yes/no check (REVIEW).
    MIRROR_SAFETY_EFFORT     default: low (REVIEW)
"""

from __future__ import annotations

from src import settings
from src.llm import DEFAULT_MODEL, ClaudeLLM


def director_llm() -> ClaudeLLM:
    return ClaudeLLM(model=settings.get("MIRROR_DIRECTOR_MODEL", DEFAULT_MODEL),
                     effort=settings.get("MIRROR_DIRECTOR_EFFORT", "low"))


def voice_llm() -> ClaudeLLM:
    return ClaudeLLM(model=settings.get("MIRROR_VOICE_MODEL", DEFAULT_MODEL),
                     effort=settings.get("MIRROR_VOICE_EFFORT", "medium"))


def safety_llm() -> ClaudeLLM:
    """Step 0's crisis check (HR-1). MIRROR_SAFETY_MODEL defaults to the director's model; effort low (REVIEW)."""
    return ClaudeLLM(model=settings.get("MIRROR_SAFETY_MODEL", settings.get("MIRROR_DIRECTOR_MODEL", DEFAULT_MODEL)),
                     effort=settings.get("MIRROR_SAFETY_EFFORT", "low"))
