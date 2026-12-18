"""The Claude agents, tested without network access or an API key.

``claude_api`` runs against a stand-in ``anthropic`` module, and ``claude_code``
against a stand-in ``claude`` executable that solves the task with the reference
solver. These tests cover the wiring (prompt, environment, answer, usage line),
not model quality.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import types
from pathlib import Path

import pytest

from opsbench.agents import claude_api, claude_code
from opsbench.agents.usage import MARKER, format_usage, parse_usage
from opsbench.harness import run_instance, write_workspace
from opsbench.splits import make_instance


def _fake_anthropic(reply_text: str, seen: dict) -> types.ModuleType:
    module = types.ModuleType("anthropic")

    class Messages:
        def create(self, **kwargs):
            seen.update(kwargs)
            return types.SimpleNamespace(
                content=[types.SimpleNamespace(type="text", text=reply_text)],
                usage=types.SimpleNamespace(input_tokens=1234, output_tokens=56),
                model=kwargs["model"],
                stop_reason="end_turn",
            )

    class Anthropic:
        def __init__(self):
            self.messages = Messages()

    module.Anthropic = Anthropic
    return module


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    inst = make_instance("vendor_dues", "public", 0)
    write_workspace(inst, tmp_path)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_usage_line_round_trip():
    line = format_usage(agent="x", input_tokens=10, cost_usd=None)
    assert line.startswith(MARKER)
    assert parse_usage(f"noise\n{line}\nmore") == [{"agent": "x", "input_tokens": 10}]
    assert parse_usage(MARKER + "{not json") == []


def test_extract_json_variants():
    assert claude_api.extract_json('Sure:\n```json\n{"a": 1}\n```') == {"a": 1}
    assert claude_api.extract_json('answer {"dues": {"X": 5}} done') == {"dues": {"X": 5}}


def test_prompt_has_every_document_but_not_metadata(workspace):
    prompt = claude_api.build_prompt(workspace)
    inst = make_instance("vendor_dues", "public", 0)
    for name in inst.files:
        assert f'path="{name}"' in prompt
    assert 'path="task.json"' not in prompt
    assert prompt.startswith(inst.prompt.splitlines()[0])


def test_api_agent_writes_answer_and_usage(workspace, monkeypatch, capsys):
    seen: dict = {}
    monkeypatch.setitem(sys.modules, "anthropic", _fake_anthropic('```json\n{"dues": {}, "total": 0}\n```', seen))
    monkeypatch.setenv("OPSBENCH_MODEL", "test-model")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.setenv("OPSBENCH_MAX_TOKENS", "321")
    assert claude_api.main() == 0
    assert json.loads((workspace / "answer.json").read_text()) == {"dues": {}, "total": 0}
    assert seen["model"] == "test-model" and seen["max_tokens"] == 321
    usage = parse_usage(capsys.readouterr().out)
    assert usage == [{"agent": "claude_api", "input_tokens": 1234, "model": "test-model", "output_tokens": 56, "stop_reason": "end_turn"}]


@pytest.mark.parametrize("missing", ["OPSBENCH_MODEL", "ANTHROPIC_API_KEY"])
def test_api_agent_refuses_without_config(workspace, monkeypatch, missing):
    monkeypatch.setitem(sys.modules, "anthropic", _fake_anthropic("{}", {}))
    monkeypatch.setenv("OPSBENCH_MODEL", "test-model")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.delenv(missing)
    assert claude_api.main() == 2
    assert not (workspace / "answer.json").exists()


def test_api_agent_reports_reply_without_json(workspace, monkeypatch):
    monkeypatch.setitem(sys.modules, "anthropic", _fake_anthropic("I could not do it.", {}))
    monkeypatch.setenv("OPSBENCH_MODEL", "test-model")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    assert claude_api.main() == 1
    assert not (workspace / "answer.json").exists()


FAKE_CLAUDE = """#!{python}
import json, subprocess, sys
args = sys.argv[1:]
tools = args[args.index("--tools") + 1]
assert "Bash" not in tools and "Read" in tools and "Write" in tools, tools
assert args[0] == "-p" and "answer.json" in args[1]
subprocess.run([{python!r}, "-m", "opsbench.agents.reference"], check=True)
print(json.dumps({{"result": "done", "total_cost_usd": 0.0123, "num_turns": 4, "is_error": False,
                  "usage": {{"input_tokens": 900, "output_tokens": 80, "cache_read_input_tokens": 5000}},
                  "model_seen": args[args.index("--model") + 1] if "--model" in args else None}}))
"""


def _fake_claude(tmp_path: Path) -> Path:
    path = tmp_path / "fake-claude"
    path.write_text(FAKE_CLAUDE.format(python=sys.executable))
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def test_claude_code_command_limits_tools():
    cmd = claude_code.build_command("/bin/claude", "some-model", "0.5")
    assert cmd[:2] == ["/bin/claude", "-p"]
    assert cmd[cmd.index("--tools") + 1] == "Read,Write,Edit,Glob,Grep"
    assert "--strict-mcp-config" in cmd
    assert cmd[cmd.index("--model") + 1] == "some-model"
    assert cmd[cmd.index("--max-budget-usd") + 1] == "0.5"
    assert "--model" not in claude_code.build_command("/bin/claude", None, None)


def test_claude_code_agent_through_harness(tmp_path, monkeypatch):
    fake = _fake_claude(tmp_path)
    monkeypatch.setenv("OPSBENCH_CLAUDE_BIN", str(fake))
    monkeypatch.setenv("OPSBENCH_MODEL", "test-model")
    inst = make_instance("rental_inventory", "public", 1)
    logs = tmp_path / "logs"
    result = run_instance(
        inst,
        f"{sys.executable} -m opsbench.agents.claude_code",
        timeout=120,
        pass_env=["OPSBENCH_CLAUDE_BIN", "OPSBENCH_MODEL"],
        log_dir=logs,
        answer_dir=tmp_path / "answers",
    )
    assert result.error is None and result.score == 1.0
    usage = parse_usage((logs / f"{inst.instance_id}.log").read_text())
    assert usage[0]["cost_usd"] == 0.0123 and usage[0]["turns"] == 4 and usage[0]["model"] == "test-model"
    assert (tmp_path / "answers" / f"{inst.instance_id}.json").is_file()


def test_claude_code_agent_without_claude(tmp_path, monkeypatch):
    monkeypatch.setenv("OPSBENCH_CLAUDE_BIN", str(tmp_path / "no-such-claude"))
    inst = make_instance("rental_inventory", "public", 1)
    result = run_instance(inst, f"{sys.executable} -m opsbench.agents.claude_code", timeout=60, pass_env=["OPSBENCH_CLAUDE_BIN"])
    assert result.error == "agent exited with status 2" and result.score == 0.0


def test_example_script_still_points_at_the_package_agent():
    text = (Path(__file__).resolve().parents[1] / "examples" / "claude_agent.py").read_text()
    assert "from opsbench.agents.claude_api import" in text
    assert os.path.basename(claude_api.__file__) == "claude_api.py"
