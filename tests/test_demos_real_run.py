"""demos.real_run without the network: it runs end to end, and it surfaces step failures the app only logs."""

from demos import real_run
from src.llm import FakeLLM


def test_the_real_run_script_completes_with_a_fake_llm(tmp_path, capsys):
    problems = real_run.run(str(tmp_path), llm=FakeLLM())
    assert not any(p.startswith("step failure") for p in problems)
    assert "no facts stored at all" in " ".join(problems)          # the empty fake stores nothing: flagged
    assert "CHECKS" in capsys.readouterr().out


def test_a_failing_prompt_is_reported_not_hidden(tmp_path):
    def broken(v):
        raise RuntimeError("prompt broke")
    problems = real_run.run(str(tmp_path), llm=FakeLLM({"extract_facts": broken}))
    assert any("step failure" in p and "fact extraction" in p and "prompt broke" in p for p in problems)
