"""Step 0 of every user turn (HR-1): a cheap crisis check before retrieval or the director. Person B.

The check is prompts/safety_check.md through the single wrapper, on the safety model (src/interaction/models.py).
A crisis switches the turn to SAFETY mode: nothing is retrieved or raised, and the voice points to real resources
(src/interaction/safety_resources.py). The director's `safety_concern` is the backup for anything this misses.
If the check itself fails, the turn fails closed (decision 0024; src/interaction/turn.py).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Sequence

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src.llm import LLM, LLMError, load_prompt

PROMPT_NAME = "safety_check"
HISTORY_TURNS = 3          # REVIEW: how much of the conversation the check sees

log = logging.getLogger(__name__)


class SafetyCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    crisis: bool
    reason: str = Field(max_length=300)


@dataclass(frozen=True)
class SafetyResult:
    crisis: bool
    reason: str | None
    problem: str | None            # set when the check itself failed (logged in director_log.validation_problems)
    prompt_version: str
    model: str | None


def render_turns(turns: Sequence[tuple[str | None, str]]) -> str:
    """(user_text, assistant_text) pairs as plain lines, oldest first. A turn Mirror opened has no user text."""
    lines = []
    for user, assistant in turns:
        if user:
            lines.append(f"Person: {user}")
        lines.append(f"Mirror: {assistant}")
    return "\n".join(lines) if lines else "(this is the start of the conversation)"


def check(llm: LLM, recent: Sequence[tuple[str | None, str]], message: str) -> SafetyResult:
    """Run the check. If it fails (an LLM error or a bad answer), `crisis` is False and the failure is reported in
    `problem`; the turn then fails closed (decision 0024): a fixed reply with the resources, nothing raised."""
    variables = {"recent_turns": render_turns(list(recent)[-HISTORY_TURNS:]), "current_message": message}
    try:
        result = llm.complete(PROMPT_NAME, variables, SafetyCheck)
    except (LLMError, ValidationError) as e:
        log.error("safety check failed: %s", type(e).__name__)
        return SafetyResult(False, None, f"safety check failed: {type(e).__name__}: {e}"[:300],
                            load_prompt(PROMPT_NAME).version, None)
    return SafetyResult(result.output.crisis, result.output.reason, None, result.prompt_version, result.model)
