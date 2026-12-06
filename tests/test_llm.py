"""src/llm.py: prompt files, the Claude wrapper's request shape, and the fake. No network."""

from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from src import llm
from src.llm import ClaudeLLM, FakeLLM, LLMError, LLMRefusal, load_prompt


class Answer(BaseModel):
    words: list[str] = []


@pytest.fixture
def prompts(tmp_path):
    (tmp_path / "echo.md").write_text(
        "# prompts/echo.md (v0.3, draft)\n\n<!-- a comment with {{ignored}} -->\n\n"
        "## System\n\nYou echo for {{who}}.\n\n## User (filled per call)\n\nSay: {{text}}\n",
        encoding="utf-8")
    return tmp_path


def test_load_prompt_reads_version_and_sections(prompts):
    p = load_prompt("echo", prompts)
    assert (p.name, p.version) == ("echo", "v0.3")
    assert p.render({"who": "Lin", "text": "hi"}) == ("You echo for Lin.", "Say: hi")


def test_render_refuses_missing_or_unexpected_variables(prompts):
    p = load_prompt("echo", prompts)
    with pytest.raises(LLMError, match="missing"):
        p.render({"who": "Lin"})
    with pytest.raises(LLMError, match="unexpected"):
        p.render({"who": "Lin", "text": "hi", "extra": 1})


def test_a_prompt_without_a_versioned_title_is_refused(tmp_path):
    (tmp_path / "bad.md").write_text("# Bad prompt\n## System\nx\n## User\ny\n", encoding="utf-8")
    with pytest.raises(LLMError, match="must start with"):
        load_prompt("bad", tmp_path)


UNDERSTANDING_PROMPTS = ["extract_facts", "generate_hypotheses", "evaluate_hypotheses", "plan_agenda", "reflect"]   # single-call prompts this wrapper loads (voice.md is multi-turn)


@pytest.mark.parametrize("name", UNDERSTANDING_PROMPTS)
def test_understanding_prompts_load(name):
    assert load_prompt(name).version.startswith("v")


def test_fake_llm_records_calls_and_uses_handlers(prompts):
    fake = FakeLLM({"echo": lambda v: {"words": [v["text"]]}}, prompts_dir=prompts)
    result = fake.complete("echo", {"who": "Lin", "text": "hello"}, Answer)
    assert result.output == Answer(words=["hello"]) and result.prompt_version == "v0.3"
    assert fake.calls[0].user == "Say: hello"
    assert FakeLLM(prompts_dir=prompts).complete("echo", {"who": "x", "text": "y"}, Answer).output == Answer()


class _FakeMessages:
    def __init__(self, response):
        self.response, self.kwargs = response, None

    def parse(self, **kwargs):
        self.kwargs = kwargs
        return self.response


def _claude_with(prompts, response, monkeypatch):
    messages = _FakeMessages(response)
    monkeypatch.setattr(ClaudeLLM, "_get_client", lambda self: SimpleNamespace(beta=SimpleNamespace(messages=messages)))
    return ClaudeLLM(model="claude-opus-5-5", effort="medium", prompts_dir=prompts), messages


def test_claude_request_shape(prompts, monkeypatch):
    ok = SimpleNamespace(stop_reason="end_turn", parsed_output=Answer(words=["a"]), model="claude-opus-5-5")
    claude, messages = _claude_with(prompts, ok, monkeypatch)
    result = claude.complete("echo", {"who": "Lin", "text": "hi"}, Answer)
    assert result.output == Answer(words=["a"]) and result.prompt_version == "v0.3"
    k = messages.kwargs
    assert k["model"] == "claude-opus-5-5" and k["output_format"] is Answer
    assert k["system"] == "You echo for Lin." and k["messages"] == [{"role": "user", "content": "Say: hi"}]
    assert k["output_config"] == {"effort": "medium"}
    assert k["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in k["betas"]


@pytest.mark.parametrize("stop, err", [("refusal", LLMRefusal), ("max_tokens", LLMError)])
def test_claude_refusal_and_cutoff_raise(prompts, monkeypatch, stop, err):
    bad = SimpleNamespace(stop_reason=stop, parsed_output=None, model="m", stop_details=None)
    claude, _ = _claude_with(prompts, bad, monkeypatch)
    with pytest.raises(err):
        claude.complete("echo", {"who": "Lin", "text": "hi"}, Answer)


def test_model_and_effort_come_from_env(monkeypatch):
    monkeypatch.setenv("MIRROR_UNDERSTANDING_MODEL", "claude-sonnet-5-5")
    monkeypatch.setenv("MIRROR_UNDERSTANDING_EFFORT", "low")
    c = ClaudeLLM()
    assert (c.model, c.effort) == ("claude-sonnet-5-5", "low")


def test_the_suite_refuses_a_real_client():
    """The autouse guard in conftest.py: this must fail-the-test, so we check it raises pytest's Failed."""
    with pytest.raises(pytest.fail.Exception):
        ClaudeLLM()._get_client()


def test_dotenv_fills_unset_variables_only(tmp_path, monkeypatch):
    from src import settings
    env = tmp_path / ".env"
    env.write_text("# comment\nMIRROR_X_A=from_file\nMIRROR_X_B='quoted'\nMIRROR_X_C=from_file\nMIRROR_X_EMPTY=\n",
                   encoding="utf-8")
    monkeypatch.setattr(settings, "_loaded", False)
    monkeypatch.setenv("MIRROR_X_C", "from_shell")
    for k in ("MIRROR_X_A", "MIRROR_X_B", "MIRROR_X_EMPTY"):
        monkeypatch.delenv(k, raising=False)
    settings.load_dotenv(env)
    import os
    assert os.environ["MIRROR_X_A"] == "from_file" and os.environ["MIRROR_X_B"] == "quoted"
    assert os.environ["MIRROR_X_C"] == "from_shell" and "MIRROR_X_EMPTY" not in os.environ
    for k in ("MIRROR_X_A", "MIRROR_X_B"):
        monkeypatch.delenv(k)
