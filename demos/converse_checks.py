"""The two open items of docs/real-api-checklist.md for the voice, against REAL Claude (Phase 3, B).

    python -m demos.converse_checks

1. Tool rounds: after MAX_TOOL_ROUNDS rounds of tool calls, the last request sends `tool_choice: none` together with
   `tools`, and the API must accept it. A natural 4-round loop is rare, so this script sets MAX_TOOL_ROUNDS to 1
   (here only): the request after the first recall call is the one that carries `tool_choice: none`.
2. Check-in opener: run_due_checkins sends Lin's advisor-meeting check-in (stub understanding, real director and
   voice), then she answers it. The second voice call starts its history with Mirror's message, so converse()
   puts the "(Mirror started this conversation.)" placeholder before it: the API must accept that, and the reply
   must not mention it.

Needs ANTHROPIC_API_KEY. About 6 Claude calls. Prints a CHECKS section for docs/real-api-checklist.md.
"""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime
from zoneinfo import ZoneInfo

from src import clock, llm
from src.contract import ResponseMode
from src.interaction import models, store
from src.interaction.background import InlineBackground
from src.interaction.checkins import run_due_checkins
from src.interaction.turn import TurnDeps, handle_turn
from src.interaction.voice_prompt import RECALL_TOOL, build_voice_variables
from src.interaction.store import Preferences
from src.understanding import store as participant_files
from tests.fixtures.stub import StubUnderstanding

NY = ZoneInfo("America/New_York")


class Recording:
    """Wraps ClaudeLLM's client so every messages.create request's tool settings are recorded."""

    def __init__(self, claude: llm.ClaudeLLM):
        self.requests: list[dict] = []
        client = claude._get_client()
        create = client.beta.messages.create

        def recorded(**kwargs):
            self.requests.append({"tools": bool(kwargs.get("tools")), "tool_choice": kwargs.get("tool_choice")})
            return create(**kwargs)
        client.beta.messages.create = recorded


def tool_rounds() -> list[str]:
    voice = models.voice_llm()
    rec = Recording(voice)
    variables = build_voice_variables(ResponseMode.REFLECT, Preferences(), "What did I tell you about my advisor meeting?",
                                      recall_offered=True)
    calls = []

    def handler(name, tool_input):
        calls.append(tool_input)
        return []                                   # nothing found, so the model may want to search again
    old = llm.MAX_TOOL_ROUNDS
    llm.MAX_TOOL_ROUNDS = 1
    try:
        out = voice.converse("voice", variables, [], [RECALL_TOOL], handler)
    finally:
        llm.MAX_TOOL_ROUNDS = old
    print(f"\n[tool rounds] model {out.model}; recall calls {calls}; requests {rec.requests}")
    print(f"[tool rounds] reply: {out.text}")
    last = rec.requests[-1]
    if not calls:
        return ["tool rounds: the model never called recall, so the tool_choice:none request wasn't exercised"]
    if not (last["tools"] and last["tool_choice"] == {"type": "none"}):
        return [f"tool rounds: the last request was {last}, expected tools with tool_choice none"]
    return []


def checkin_opener() -> list[str]:
    problems: list[str] = []
    with tempfile.TemporaryDirectory(prefix="mirror-check-") as tmp:
        clock.freeze(datetime(2026, 12, 9, 9, 0, tzinfo=NY))
        stub = StubUnderstanding.from_persona("P1")
        participant_files.create_participant(stub.participant_id, stub.timezone, tmp)
        voice = models.voice_llm()
        rec = Recording(voice)
        deps = TurnDeps(understanding=stub, safety_llm=models.safety_llm(), director_llm=models.director_llm(),
                        voice_llm=voice, data_dir=tmp, background=InlineBackground(), sleep=lambda s: None)
        [outcome] = run_due_checkins(clock.now(), deps, [stub.participant_id])
        if outcome.status != "sent":
            return [f"check-in opener: not sent ({outcome.status})"]
        conn = store.open_participant(stub.participant_id, tmp)
        try:
            opener = store.recent_turns(conn, outcome.conversation_id)[0].assistant_text
        finally:
            conn.close()
        print(f"\n[check-in] opener: {opener}")
        clock.advance(minutes=20)
        reply = handle_turn(stub.participant_id, outcome.conversation_id,
                            "It went okay I guess. He wants me to rewrite most of chapter 2 though.", deps)
        print(f"[check-in] her answer -> {reply.response_mode.value}: {reply.reply}")
        print(f"[check-in] voice requests: {len(rec.requests)}")
        if stub.agenda["ag_advisor_meeting"].status != "done":
            problems.append("check-in opener: mark_agenda_done wasn't called")
        lowered = reply.reply.lower()
        if any(w in lowered for w in ("started this conversation", "placeholder", "(mirror")):
            problems.append("check-in opener: the reply mentions the placeholder")
    return problems


def main() -> int:
    problems: list[str] = []
    for check in (tool_rounds, checkin_opener):
        try:
            problems += check()
        except llm.LLMError as e:
            problems.append(f"{check.__name__}: LLMError {e}")
    print("\nCHECKS")
    print("\n".join(f"- {p}" for p in problems) if problems else "- all passed")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
