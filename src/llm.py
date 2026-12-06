"""The single wrapper through which Mirror calls Claude.

- Prompts live in versioned files under prompts/ (never inline in code). Each file starts with
  a title line "# prompts/<name>.md (vX.Y, ...)" and has a "## System" section and a "## User"
  section; code fills the {{placeholders}} in both.
- Every call returns a validated Pydantic object (structured outputs), plus the prompt version
  that produced it, so stored results and logs can say which prompt made them.
- converse() is the multi-turn variant (free-text reply, optional client-side tools such as the
  voice's recall tool, tool loop inside). Added by Person B for the voice; A reviews.
- Tests and demos use FakeLLM, which never touches the network.

Credentials: the SDK finds them itself (ANTHROPIC_API_KEY, or an `ant auth login` profile).
Settings read from the environment (a .env file in the repo root is loaded if present):
    MIRROR_UNDERSTANDING_MODEL   default claude-opus-5-5
    MIRROR_UNDERSTANDING_EFFORT  default medium (low | medium | high | xhigh | max)
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Generic, Protocol, TypeVar

from pydantic import BaseModel

from src import settings

ROOT = Path(__file__).resolve().parent.parent
PROMPTS_DIR = ROOT / "prompts"
DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_EFFORT = "medium"

T = TypeVar("T", bound=BaseModel)

_TITLE = re.compile(r"^#\s*prompts/(?P<name>[\w-]+)\.md\s*\((?P<version>v[\d.]+)")
_SECTION = re.compile(r"^##\s+(System|User)\b.*$", re.M)
_PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")
_COMMENT = re.compile(r"<!--.*?-->", re.S)


class LLMError(RuntimeError):
    pass


class LLMRefusal(LLMError):
    """Claude (and any fallback model) declined the request."""


# --------------------------------------------------------------------------- prompts

@dataclass(frozen=True)
class Prompt:
    name: str
    version: str
    system: str
    user: str

    def render(self, variables: dict[str, Any]) -> tuple[str, str]:
        """Fill {{placeholders}} in both sections. Every placeholder must be given, and nothing extra."""
        needed = set(_PLACEHOLDER.findall(self.system)) | set(_PLACEHOLDER.findall(self.user))
        missing, extra = needed - variables.keys(), variables.keys() - needed
        if missing or extra:
            raise LLMError(f"prompt {self.name} {self.version}: missing {sorted(missing)}, unexpected {sorted(extra)}")
        fill = lambda text: _PLACEHOLDER.sub(lambda m: str(variables[m.group(1)]), text)
        return fill(self.system), fill(self.user)


def load_prompt(name: str, prompts_dir: Path = PROMPTS_DIR) -> Prompt:
    path = prompts_dir / f"{name}.md"
    text = path.read_text(encoding="utf-8")
    title = _TITLE.match(text.splitlines()[0] if text else "")
    if not title or title.group("name") != name:
        raise LLMError(f"{path.name} must start with '# prompts/{name}.md (vX.Y, ...)'")
    parts = _SECTION.split(_COMMENT.sub("", text))
    sections = {parts[i]: parts[i + 1].strip() for i in range(1, len(parts) - 1, 2)}
    if set(sections) != {"System", "User"}:
        raise LLMError(f"{path.name} needs exactly one '## System' and one '## User' section")
    return Prompt(name, title.group("version"), sections["System"], sections["User"])


# --------------------------------------------------------------------------- the interface

@dataclass(frozen=True)
class LLMResult(Generic[T]):
    output: T
    prompt_name: str
    prompt_version: str
    model: str


@dataclass(frozen=True)
class ToolCall:
    """One tool call made during converse(): what the model asked for and what the handler returned."""
    name: str
    input: dict[str, Any]
    output: Any
    is_error: bool = False


@dataclass(frozen=True)
class ConverseResult:
    """A free-text reply from a multi-turn call, plus every tool call made on the way."""
    text: str
    tool_calls: list[ToolCall]
    prompt_name: str
    prompt_version: str
    model: str


# A tool handler gets (tool name, tool input) and returns something JSON-serialisable.
ToolHandler = Callable[[str, dict[str, Any]], Any]

MAX_TOOL_ROUNDS = 4   # after this many rounds of tool calls, the model must answer without tools
# The Messages API needs the first message to be the user's. A conversation Mirror opened (a check-in) starts
# with an assistant message, so converse() puts this placeholder before it.
OPENER_PLACEHOLDER = "(Mirror started this conversation.)"


class LLM(Protocol):
    def complete(self, prompt_name: str, variables: dict[str, Any], schema: type[T]) -> LLMResult[T]:
        """Render prompts/<prompt_name>.md with `variables` and return Claude's answer as `schema`."""
        ...

    def converse(self, prompt_name: str, variables: dict[str, Any], messages: list[dict[str, str]],
                 tools: list[dict[str, Any]] | None = None, tool_handler: ToolHandler | None = None
                 ) -> ConverseResult:
        """Multi-turn call with a free-text reply (added for the voice, Person B).

        The rendered System section is the system prompt. `messages` is the earlier conversation as
        [{"role": "user"|"assistant", "content": str}], oldest first; the rendered User section is sent
        after it as the newest user message. `tools` are Claude tool definitions; each tool call is
        answered by `tool_handler(name, input)` inside this method, up to MAX_TOOL_ROUNDS rounds."""
        ...


# --------------------------------------------------------------------------- the real one

class ClaudeLLM:
    def __init__(self, model: str | None = None, effort: str | None = None, prompts_dir: Path = PROMPTS_DIR):
        self.model = model or settings.get("MIRROR_UNDERSTANDING_MODEL", DEFAULT_MODEL)
        self.effort = effort or settings.get("MIRROR_UNDERSTANDING_EFFORT", DEFAULT_EFFORT)
        self.prompts_dir = prompts_dir
        self._client = None

    def _get_client(self):
        if self._client is None:
            import anthropic   # imported here so code that never calls Claude doesn't need it
            settings.load_dotenv()   # ANTHROPIC_API_KEY may be in .env
            self._client = anthropic.Anthropic()
        return self._client

    def complete(self, prompt_name: str, variables: dict[str, Any], schema: type[T]) -> LLMResult[T]:
        prompt = load_prompt(prompt_name, self.prompts_dir)
        system, user = prompt.render(variables)
        response = self._get_client().beta.messages.parse(
            model=self.model,
            max_tokens=16000,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_format=schema,
            output_config={"effort": self.effort},
            # On a safety decline, the API retries on Anthropic's recommended fallback model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if response.stop_reason == "refusal":
            raise LLMRefusal(f"{prompt_name} {prompt.version}: declined ({getattr(response, 'stop_details', None)})")
        if response.stop_reason == "max_tokens":
            raise LLMError(f"{prompt_name} {prompt.version}: output cut off at max_tokens")
        if response.parsed_output is None:
            raise LLMError(f"{prompt_name} {prompt.version}: no structured output (stop_reason={response.stop_reason})")
        return LLMResult(response.parsed_output, prompt_name, prompt.version, response.model)

    def converse(self, prompt_name: str, variables: dict[str, Any], messages: list[dict[str, str]],
                 tools: list[dict[str, Any]] | None = None, tool_handler: ToolHandler | None = None
                 ) -> ConverseResult:
        prompt = load_prompt(prompt_name, self.prompts_dir)
        system, user = prompt.render(variables)
        history: list[dict[str, Any]] = [*_check_messages(messages), {"role": "user", "content": user}]
        calls: list[ToolCall] = []
        for round_ in range(MAX_TOOL_ROUNDS + 1):
            extra: dict[str, Any] = {}
            if tools:
                extra["tools"] = tools
                if round_ == MAX_TOOL_ROUNDS:          # out of rounds: answer with what you have
                    extra["tool_choice"] = {"type": "none"}
            response = self._get_client().beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=system,
                messages=history,
                output_config={"effort": self.effort},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                **extra,
            )
            if response.stop_reason == "refusal":
                raise LLMRefusal(f"{prompt_name} {prompt.version}: declined ({getattr(response, 'stop_details', None)})")
            if response.stop_reason == "max_tokens":
                raise LLMError(f"{prompt_name} {prompt.version}: reply cut off at max_tokens")
            if response.stop_reason == "pause_turn":
                history.append({"role": "assistant", "content": response.content})
                continue
            uses = [b for b in response.content if b.type == "tool_use"]
            if response.stop_reason != "tool_use" or not uses:
                text = _require_text("".join(b.text for b in response.content if b.type == "text"),
                                     prompt_name, prompt.version)
                return ConverseResult(text, calls, prompt_name, prompt.version, response.model)
            if tool_handler is None:
                raise LLMError(f"{prompt_name} {prompt.version}: the model called a tool but no tool_handler was given")
            history.append({"role": "assistant", "content": response.content})
            results = []
            for use in uses:                            # all results go back in ONE user message
                call = _run_tool(tool_handler, use.name, dict(use.input))
                calls.append(call)
                results.append({"type": "tool_result", "tool_use_id": use.id,
                                "content": json.dumps(call.output, default=str), "is_error": call.is_error})
            history.append({"role": "user", "content": results})
        raise LLMError(f"{prompt_name} {prompt.version}: no reply after {MAX_TOOL_ROUNDS} tool rounds")


def _check_messages(messages: list[dict[str, str]]) -> list[dict[str, str]]:
    """Validate the history and return what is sent: if Mirror spoke first (a check-in opener), a placeholder
    user message goes before it, because the API needs the first message to be the user's."""
    for m in messages:
        if m.get("role") not in ("user", "assistant") or not isinstance(m.get("content"), str):
            raise LLMError(f"converse messages must be {{'role': 'user'|'assistant', 'content': str}}: {m!r}")
    out = list(messages)
    if out and out[0]["role"] == "assistant":
        out.insert(0, {"role": "user", "content": OPENER_PLACEHOLDER})
    return out


def _require_text(text: str, prompt_name: str, version: str) -> str:
    """A reply the user would see as blank is an error, never a silent empty message."""
    if not text.strip():
        raise LLMError(f"{prompt_name} {version}: the reply was empty")
    return text.strip()


def _run_tool(handler: ToolHandler, name: str, tool_input: dict[str, Any]) -> ToolCall:
    """Run one tool call. A failing tool is reported to the model as an error, never raised mid-reply."""
    try:
        return ToolCall(name, tool_input, handler(name, tool_input))
    except Exception as e:                              # the model sees the error and can answer without it
        return ToolCall(name, tool_input, {"error": f"{type(e).__name__}: {e}"}, is_error=True)


# --------------------------------------------------------------------------- the fake one (tests, demos)

@dataclass
class FakeCall:
    prompt_name: str
    variables: dict[str, Any]
    system: str
    user: str
    messages: list[dict[str, str]] | None = None   # set for converse() calls only


@dataclass
class FakeLLM:
    """Never calls the network. `handlers` maps a prompt name to a function that gets the call's
    variables and returns either the schema object or a dict to validate into it. A prompt with no
    handler returns the schema's empty default (e.g. no facts). Every call is recorded in `calls`.

    Prompts are still loaded and rendered for real, so a broken prompt file fails in tests too.
    """
    handlers: dict[str, Callable[[dict[str, Any]], Any]] = field(default_factory=dict)
    prompts_dir: Path = PROMPTS_DIR
    calls: list[FakeCall] = field(default_factory=list)
    converse_handlers: dict[str, Callable[..., str]] = field(default_factory=dict)

    def complete(self, prompt_name: str, variables: dict[str, Any], schema: type[T]) -> LLMResult[T]:
        prompt = load_prompt(prompt_name, self.prompts_dir)
        system, user = prompt.render(variables)
        self.calls.append(FakeCall(prompt_name, variables, system, user))
        handler = self.handlers.get(prompt_name)
        raw = handler(variables) if handler else {}
        output = raw if isinstance(raw, schema) else schema.model_validate(raw)
        return LLMResult(output, prompt_name, prompt.version, "fake")

    def converse(self, prompt_name: str, variables: dict[str, Any], messages: list[dict[str, str]],
                 tools: list[dict[str, Any]] | None = None, tool_handler: ToolHandler | None = None
                 ) -> ConverseResult:
        """`converse_handlers[prompt_name](variables, messages, call_tool)` returns the reply text.
        `call_tool(name, input)` runs the real tool_handler and records the call, as ClaudeLLM does.
        An empty or whitespace-only reply (including having no handler) raises LLMError, as ClaudeLLM does.
        The history is normalised like ClaudeLLM's (a placeholder user message before a check-in opener)."""
        prompt = load_prompt(prompt_name, self.prompts_dir)
        system, user = prompt.render(variables)
        sent = _check_messages(messages)
        self.calls.append(FakeCall(prompt_name, variables, system, user, sent))
        made: list[ToolCall] = []
        known = {t.get("name") for t in tools or []}

        def call_tool(name: str, tool_input: dict[str, Any]) -> Any:
            if name not in known or tool_handler is None:
                raise LLMError(f"fake converse: tool {name!r} was not offered")
            if len(made) >= MAX_TOOL_ROUNDS:
                raise LLMError("fake converse: too many tool calls")
            made.append(_run_tool(tool_handler, name, tool_input))
            return made[-1].output

        handler = self.converse_handlers.get(prompt_name)
        text = handler(variables, list(sent), call_tool) if handler else ""
        return ConverseResult(_require_text(text, prompt_name, prompt.version), made, prompt_name, prompt.version, "fake")
