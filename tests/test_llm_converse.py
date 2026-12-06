"""src/llm.py converse(): the multi-turn call with a tool loop (added for the voice). No network."""

from types import SimpleNamespace

import pytest

from src.llm import MAX_TOOL_ROUNDS, OPENER_PLACEHOLDER, ClaudeLLM, FakeLLM, LLMError, LLMRefusal

RECALL = {"name": "recall", "description": "look things up",
          "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}


@pytest.fixture
def prompts(tmp_path):
    (tmp_path / "chat.md").write_text(
        "# prompts/chat.md (v0.2, draft)\n\n## System\n\nYou talk to {{who}}.\n\n## User\n\n{{message}}\n",
        encoding="utf-8")
    return tmp_path


# --------------------------------------------------------------------------- ClaudeLLM, with a scripted client

def _text(t):
    return SimpleNamespace(type="text", text=t)


def _use(uid, query):
    return SimpleNamespace(type="tool_use", id=uid, name="recall", input={"query": query})


class _Scripted:
    """Returns the scripted responses in order and records each request's kwargs (copied)."""
    def __init__(self, responses):
        self.responses, self.requests = list(responses), []

    def create(self, **kwargs):
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        return self.responses.pop(0)


def _claude(prompts, monkeypatch, responses):
    scripted = _Scripted(responses)
    monkeypatch.setattr(ClaudeLLM, "_get_client", lambda self: SimpleNamespace(beta=SimpleNamespace(messages=scripted)))
    return ClaudeLLM(model="claude-opus-5-5", effort="medium", prompts_dir=prompts), scripted


def _resp(stop, *blocks):
    return SimpleNamespace(stop_reason=stop, content=list(blocks), model="claude-opus-5-5", stop_details=None)


def test_plain_reply_request_shape(prompts, monkeypatch):
    claude, s = _claude(prompts, monkeypatch, [_resp("end_turn", _text("Hi Lin."))])
    history = [{"role": "user", "content": "earlier"}, {"role": "assistant", "content": "reply"}]
    out = claude.converse("chat", {"who": "Lin", "message": "hello"}, history)
    assert out.text == "Hi Lin." and out.tool_calls == [] and out.prompt_version == "v0.2"
    k = s.requests[0]
    assert k["system"] == "You talk to Lin."
    assert k["messages"] == history + [{"role": "user", "content": "hello"}]
    assert "tools" not in k and k["output_config"] == {"effort": "medium"} and k["fallbacks"] == "default"


def test_tool_loop_runs_the_handler_and_sends_results_back(prompts, monkeypatch):
    claude, s = _claude(prompts, monkeypatch, [
        _resp("tool_use", _text("Let me check."), _use("tu_1", "advisor"), _use("tu_2", "meeting")),
        _resp("end_turn", _text("It's on Tuesday."))])
    seen = []
    out = claude.converse("chat", {"who": "Lin", "message": "when?"}, [], [RECALL],
                          lambda name, inp: seen.append(inp["query"]) or [{"fact": inp["query"]}])
    assert out.text == "It's on Tuesday." and seen == ["advisor", "meeting"]
    assert [c.input["query"] for c in out.tool_calls] == ["advisor", "meeting"]
    second = s.requests[1]["messages"]
    assert second[-2]["role"] == "assistant"
    results = second[-1]["content"]                      # both results in ONE user message
    assert second[-1]["role"] == "user" and [r["tool_use_id"] for r in results] == ["tu_1", "tu_2"]
    assert s.requests[0]["tools"] == [RECALL]


def test_a_failing_tool_is_reported_to_the_model_not_raised(prompts, monkeypatch):
    claude, s = _claude(prompts, monkeypatch, [_resp("tool_use", _use("tu_1", "x")), _resp("end_turn", _text("ok"))])

    def boom(name, inp):
        raise RuntimeError("db closed")
    out = claude.converse("chat", {"who": "Lin", "message": "m"}, [], [RECALL], boom)
    assert out.tool_calls[0].is_error and s.requests[1]["messages"][-1]["content"][0]["is_error"] is True


def test_last_round_forbids_more_tool_calls(prompts, monkeypatch):
    rounds = [_resp("tool_use", _use(f"tu_{i}", "q")) for i in range(MAX_TOOL_ROUNDS)] + [_resp("end_turn", _text("done"))]
    claude, s = _claude(prompts, monkeypatch, rounds)
    out = claude.converse("chat", {"who": "Lin", "message": "m"}, [], [RECALL], lambda n, i: [])
    assert out.text == "done" and len(out.tool_calls) == MAX_TOOL_ROUNDS
    assert s.requests[-1]["tool_choice"] == {"type": "none"}
    assert all("tool_choice" not in r for r in s.requests[:-1])


@pytest.mark.parametrize("stop, err", [("refusal", LLMRefusal), ("max_tokens", LLMError)])
def test_refusal_and_cutoff_raise(prompts, monkeypatch, stop, err):
    claude, _ = _claude(prompts, monkeypatch, [_resp(stop)])
    with pytest.raises(err):
        claude.converse("chat", {"who": "Lin", "message": "m"}, [])


def test_bad_messages_are_refused(prompts, monkeypatch):
    claude, _ = _claude(prompts, monkeypatch, [])
    with pytest.raises(LLMError, match="role"):
        claude.converse("chat", {"who": "Lin", "message": "m"}, [{"role": "system", "content": "x"}])


# --------------------------------------------------------------------------- FakeLLM.converse

def test_fake_converse_records_and_runs_tools(prompts):
    def reply(variables, messages, call_tool):
        found = call_tool("recall", {"query": "advisor"})
        return f"{variables['who']}: {found[0]}"
    fake = FakeLLM(prompts_dir=prompts, converse_handlers={"chat": reply})
    out = fake.converse("chat", {"who": "Lin", "message": "m"}, [{"role": "user", "content": "a"}],
                        [RECALL], lambda name, inp: ["Tuesday"])
    assert out.text == "Lin: Tuesday" and out.tool_calls[0].output == ["Tuesday"] and out.model == "fake"
    assert fake.calls[0].messages == [{"role": "user", "content": "a"}] and fake.calls[0].user == "m"


def test_fake_converse_refuses_a_tool_it_was_not_given(prompts):
    fake = FakeLLM(prompts_dir=prompts, converse_handlers={"chat": lambda v, m, call: call("recall", {})})
    with pytest.raises(LLMError, match="not offered"):
        fake.converse("chat", {"who": "Lin", "message": "m"}, [])
    with pytest.raises(LLMError, match="empty"):
        FakeLLM(prompts_dir=prompts).converse("chat", {"who": "x", "message": "y"}, [])      # no handler


@pytest.mark.parametrize("reply", ["", "   \n\t "])
def test_fake_converse_refuses_an_empty_reply(prompts, reply):
    fake = FakeLLM(prompts_dir=prompts, converse_handlers={"chat": lambda v, m, call: reply})
    with pytest.raises(LLMError, match="empty"):
        fake.converse("chat", {"who": "Lin", "message": "m"}, [])


def test_claude_converse_refuses_an_empty_reply(prompts, monkeypatch):
    claude, _ = _claude(prompts, monkeypatch, [_resp("end_turn", _text("  "))])
    with pytest.raises(LLMError, match="empty"):
        claude.converse("chat", {"who": "Lin", "message": "m"}, [])


def test_a_checkin_opener_gets_a_placeholder_user_message_first(prompts, monkeypatch):
    opener = [{"role": "assistant", "content": "Hi! How did the advisor meeting go?"}]
    claude, s = _claude(prompts, monkeypatch, [_resp("end_turn", _text("Glad to hear it."))])
    claude.converse("chat", {"who": "Lin", "message": "It went well!"}, opener)
    sent = s.requests[0]["messages"]
    assert sent[0] == {"role": "user", "content": OPENER_PLACEHOLDER} and sent[1] == opener[0]
    assert sent[-1] == {"role": "user", "content": "It went well!"}
    fake = FakeLLM(prompts_dir=prompts, converse_handlers={"chat": lambda v, m, call: "ok"})
    fake.converse("chat", {"who": "Lin", "message": "It went well!"}, opener)
    assert fake.calls[0].messages == [{"role": "user", "content": OPENER_PLACEHOLDER}, opener[0]]
    assert opener == [{"role": "assistant", "content": "Hi! How did the advisor meeting go?"}]   # caller's list untouched


def test_a_history_that_starts_with_the_user_is_sent_unchanged(prompts, monkeypatch):
    claude, s = _claude(prompts, monkeypatch, [_resp("end_turn", _text("ok"))])
    history = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]
    claude.converse("chat", {"who": "Lin", "message": "c"}, history)
    assert s.requests[0]["messages"][:2] == history
