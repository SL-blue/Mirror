"""Builds the voice's prompt variables from what the director cleared (prompts/voice.md). Person B. No LLM.

The voice sees the conversation, the facts the director chose, the response mode, and ONLY the raise guidance
that render_raise_guidance() produces for the one cleared item. Held beliefs never reach it (HR-10), and it
never sees enums or ids: code turns structure into plain language here.

build_voice_variables() takes only the cleared item, never the candidate list, so a held item has no way in.
find_hr10_leaks() is the runtime check the turn pipeline runs on the rendered prompt anyway. It checks only what
code builds (the system and user text), never the conversation history.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Sequence

from src.contract import EpisodeSnippet, HypothesisItem, ResponseMode, SharedFact
from src.interaction.director_schema import RAISE_MODES, RaiseInstruction, render_raise_guidance, scrub_ids
from src.interaction.store import Preferences

PROMPT_NAME = "voice"

MODE_INSTRUCTIONS = {   # REVIEW: wording, together with the voice evals (E-070 to E-073)
    ResponseMode.LISTEN: "Mainly listen. Acknowledge what they said and how it seems to feel. Don't give advice or interpret.",
    ResponseMode.REFLECT: "Reflect back what they said and what they seem to feel. Don't give advice.",
    ResponseMode.ASK: "Ask one open question that helps them think it through.",
    ResponseMode.OFFER_HYPOTHESIS: "Bring up the one idea below, as described, and leave room for them to disagree.",
    ResponseMode.SUGGEST_ACTION: "Suggest one small, concrete next step they could take.",
    ResponseMode.PRACTICAL_HELP: "Help with the task they asked about, practically and briefly.",
    ResponseMode.REPAIR: "You misread them. Acknowledge it plainly and take their correction, without defending your earlier read.",
    ResponseMode.CHECK_IN: "You're starting this conversation yourself. Ask about the thing below lightly, in one or two sentences.",
    ResponseMode.SAFETY: ("They may be in crisis. Respond with warmth and care, don't interpret or analyse, and point them to "
                          "the support resources below."),
}

DIRECTNESS_LINES = {   # REVIEW
    "gentle": "Be warm and gentle. Soften suggestions.",
    "direct": "Be direct and plain. Say things simply, without padding.",
}
LENGTH_LINE = "Keep replies short: 2 to 4 sentences unless they ask for more."   # REVIEW

NO_FACTS = "(nothing in particular)"
RECALL_LINE = ("They mentioned something from before. If you don't see it here, use the `recall` tool to look it up, "
               "and use what it returns only to answer what they asked about. If you can't find it, say so plainly; "
               "never pretend to remember.")   # REVIEW, with E-070 and E-071
NO_RECALL_LINE = ("If they ask about something from before that you don't see here, say plainly that you don't have "
                  "it in front of you; never pretend to remember.")
OPENING_MESSAGE = "(You are starting this conversation. Write your opening message.)"
# An idea raised earlier in this conversation is still in the chat history, but its guidance (and the basis behind
# it) is only in the prompt of the turn that raised it. Without this line the voice later reads its own remark,
# finds nothing behind it, and takes it back as a made-up memory. Content-free on purpose: the item may be held
# now, so nothing about it may reach the prompt (HR-10). REVIEW, with E-078.
EARLIER_IDEA_LINE = ("Earlier in this conversation you offered them an idea about themselves. It was based on things "
                     "they had told you before, even though you can't see those things now. Don't take it back or "
                     "apologize for it on your own. If they have already corrected it, their correction stands: "
                     "don't bring the idea up again. If they ask where it came from, say it came from things they "
                     "had mentioned before.")

RECALL_TOOL: dict[str, Any] = {
    "name": "recall",
    "description": ("Search what this person has told you before: facts about their life and their own past words. "
                    "Use it when they refer to something you don't see in this conversation. Returns short excerpts, "
                    "or nothing if there is no match."),
    "input_schema": {"type": "object", "additionalProperties": False, "required": ["query"],
                     "properties": {"query": {"type": "string", "description": "a few words about what to look for"}}},
}


def preference_lines(prefs: Preferences) -> str:
    return f"{DIRECTNESS_LINES[prefs.directness]} {LENGTH_LINE}"


def facts_block(facts: Sequence[SharedFact]) -> str:
    if not facts:
        return NO_FACTS
    return "\n".join(f"- {f.subject}: {f.fact}" for f in facts)


_QUOTED = re.compile(r'"([^"\n]{1,40})"|\u201c([^\u201d\n]{1,40})\u201d')


def their_quoted_words(item: HypothesisItem) -> list[str]:
    """The person's own words that the item quotes (decision 0019 puts them in double quotes), in order."""
    seen: list[str] = []
    for text in (item.statement, item.basis or ""):
        for m in _QUOTED.finditer(text):
            w = (m.group(1) or m.group(2)).strip()
            if w and w.lower() not in (x.lower() for x in seen):
                seen.append(w)
    return seen


def own_words_line(item: HypothesisItem, their_words: Sequence[str]) -> str:
    """E-074 (decision 0019): a word of theirs that the idea quotes, and that they haven't used in this
    conversation, is not to be said back to them. Empty when there is none."""
    said = " ".join(their_words).lower()
    unused = [w for w in their_quoted_words(item)
              if not re.search(r"(?<!\w)" + re.escape(w.lower()) + r"(?!\w)", said)]
    if not unused:
        return ""
    words = ", ".join(f'"{w}"' for w in unused)
    return (f"They haven't said {words} in this conversation, so don't use "
            f"{'that word' if len(unused) == 1 else 'those words'} yourself.")


def build_voice_variables(mode: ResponseMode, prefs: Preferences, current_message: str | None,
                          facts: Sequence[SharedFact] = (),
                          raise_: tuple[RaiseInstruction, HypothesisItem] | None = None,
                          checkin_description: str | None = None,
                          safety_resources: str | None = None, recall_offered: bool = False,
                          their_words: Sequence[str] = (), earlier_idea_in_history: bool = False) -> dict[str, str]:
    """The variables for prompts/voice.md. Pass only what the director cleared (and code validated):
    the chosen facts, and the single raised item with its instruction, if any. `recall_offered` says whether the
    recall tool comes with this call (the director's use_recall). `their_words` are the person's messages in this
    conversation, including the current one (for own_words_line, E-074). `earlier_idea_in_history` says whether
    an earlier turn in the history the voice sees raised an idea (EARLIER_IDEA_LINE, E-078).
    A raise is allowed in offer_hypothesis, and in check_in for an opener (decision 0022)."""
    if raise_ is not None and mode not in RAISE_MODES:
        raise ValueError("a raise needs response mode offer_hypothesis (or check_in for an opener)")
    if mode == ResponseMode.SAFETY and raise_ is not None:
        raise ValueError("nothing is raised in safety mode (HR-1)")
    raise_block = ""
    if raise_ is not None:
        instr, item = raise_
        if instr.item_id != item.id:
            raise ValueError("raise instruction and item don't match")
        raise_block = ("One idea you may bring up this turn:\n" + render_raise_guidance(instr, item))
        if line := own_words_line(item, their_words):
            raise_block += "\n" + line
    checkin_block = ""
    if checkin_description:
        checkin_block = (f"You're reaching out first, about this: {checkin_description}. "
                         "Keep it light and easy to ignore.")
    instruction = MODE_INSTRUCTIONS[mode]
    if mode == ResponseMode.CHECK_IN and raise_ is not None:
        instruction = f"{instruction} If it fits naturally, you may also bring up the one idea below."
    if mode == ResponseMode.SAFETY and safety_resources:
        instruction = f"{instruction}\n{safety_resources}"
    return {
        "mode_instruction": instruction,
        "preference_instructions": preference_lines(prefs),
        "facts_block": facts_block(facts),
        "raise_block": raise_block,
        "earlier_idea_block": EARLIER_IDEA_LINE if earlier_idea_in_history and mode != ResponseMode.SAFETY else "",
        "checkin_block": checkin_block,
        "recall_block": RECALL_LINE if recall_offered else NO_RECALL_LINE,
        "current_message": current_message if current_message else OPENING_MESSAGE,
    }


def recall_for_voice(results: Iterable[SharedFact | EpisodeSnippet]) -> tuple[list[dict[str, str]], list[str]]:
    """Turn recall() results into what the voice sees (plain text, no ids) and the ids for director_log."""
    shown, ids = [], []
    for r in results:
        if isinstance(r, SharedFact):
            shown.append({"about": r.subject, "fact": r.fact, "mentioned": r.mentioned_at.date().isoformat()})
            ids.append(r.id)
        else:
            shown.append({"they_said": scrub_ids(r.excerpt), "on": r.at.date().isoformat()})
            ids.append(r.episode_id)
    return shown, ids


# --------------------------------------------------------------------------- HR-10

_ENUM_WORDS = re.compile(r"\b(?:SPECULATIVE|TENTATIVE|MODERATE|STRONG|ESTABLISHED|offer_hypothesis|practical_help|"
                         r"suggest_action|check_in|self-image-touch|relationship-strain|"
                         r"unresolved-emotional-territory|failure-or-shame|values-conflict)\b")
_ID_LIKE = re.compile(r"\b(?:ep|h|f|ag|rx|rev|refl)_[A-Za-z0-9_-]+")


def find_hr10_leaks(system: str, user: str, held: Iterable[HypothesisItem]) -> list[str]:
    """Problems in the code-built voice prompt: the rendered system and user text of prompts/voice.md
    (and any other text code builds for the voice, such as recall results, passed the same way).
    An empty list means it is clean.

    Checked: a held item's statement or id, any internal id, any enum label.
    Never checked: the conversation history. It is what the user and Mirror actually said: it may quote an
    earlier raise, and the user may write anything ("I'm STRONG-willed", an id they saw). Code doesn't build it."""
    text = f"{system}\n{user}"
    problems = []
    for item in held:
        if item.id in text:
            problems.append(f"held item id {item.id} in the voice prompt")
        if item.statement.strip() and item.statement.strip().lower() in text.lower():
            problems.append(f"held item statement of {item.id} in the voice prompt")
    problems += [f"internal id {m} in the voice prompt" for m in sorted(set(_ID_LIKE.findall(text)))]
    problems += [f"enum label {m} in the voice prompt" for m in sorted(set(_ENUM_WORDS.findall(text)))]
    return problems
