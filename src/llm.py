"""The single wrapper through which Mirror calls Claude.

- Prompts live in versioned files under prompts/ (never inline in code). Each file starts with
  a title line "# prompts/<name>.md (vX.Y, ...)" and has a "## System" section and a "## User"
  section; code fills the {{placeholders}} in both.
- Every call returns a validated Pydantic object (structured outputs), plus the prompt version
  that produced it, so stored results and logs can say which prompt made them.
- Tests and demos use FakeLLM, which never touches the network.

Credentials: the SDK finds them itself (ANTHROPIC_API_KEY, or an `ant auth login` profile).
Settings read from the environment (a .env file in the repo root is loaded if present):
    MIRROR_UNDERSTANDING_MODEL   default claude-opus-5-5
    MIRROR_UNDERSTANDING_EFFORT  default medium (low | medium | high | xhigh | max)
"""

from __future__ import annotations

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


class LLM(Protocol):
    def complete(self, prompt_name: str, variables: dict[str, Any], schema: type[T]) -> LLMResult[T]:
        """Render prompts/<prompt_name>.md with `variables` and return Claude's answer as `schema`."""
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


# --------------------------------------------------------------------------- the fake one (tests, demos)

@dataclass
class FakeCall:
    prompt_name: str
    variables: dict[str, Any]
    system: str
    user: str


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

    def complete(self, prompt_name: str, variables: dict[str, Any], schema: type[T]) -> LLMResult[T]:
        prompt = load_prompt(prompt_name, self.prompts_dir)
        system, user = prompt.render(variables)
        self.calls.append(FakeCall(prompt_name, variables, system, user))
        handler = self.handlers.get(prompt_name)
        raw = handler(variables) if handler else {}
        output = raw if isinstance(raw, schema) else schema.model_validate(raw)
        return LLMResult(output, prompt_name, prompt.version, "fake")
