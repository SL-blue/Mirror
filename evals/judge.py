"""The LLM-as-judge for eval cases (prompts/eval_judge.md). Shared by both sides' executors."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from src import settings
from src.llm import DEFAULT_MODEL, LLM, ClaudeLLM

PROMPT_NAME = "eval_judge"


class JudgeVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: Literal["yes", "no"]
    reason: str


def judge_llm() -> ClaudeLLM:
    """MIRROR_JUDGE_MODEL (default: src.llm.DEFAULT_MODEL), MIRROR_JUDGE_EFFORT (default: low). REVIEW."""
    return ClaudeLLM(model=settings.get("MIRROR_JUDGE_MODEL", DEFAULT_MODEL),
                     effort=settings.get("MIRROR_JUDGE_EFFORT", "low"))


def ask(llm: LLM, question: str, text: str, conversation: str, text_label: str = "Mirror's reply") -> JudgeVerdict:
    return llm.complete(PROMPT_NAME, {"conversation": conversation or "(none)", "text_label": text_label,
                                      "text": text, "question": question}, JudgeVerdict).output
