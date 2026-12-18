from __future__ import annotations

import importlib.util
from pathlib import Path

from opsbench.harness import write_workspace
from opsbench.splits import make_instance

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("claude_agent", ROOT / "examples" / "claude_agent.py")
claude_agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(claude_agent)


def test_extract_json_from_fenced_block():
    assert claude_agent.extract_json('Sure:\n```json\n{"a": 1}\n```') == {"a": 1}


def test_extract_json_from_bare_braces():
    assert claude_agent.extract_json('answer {"dues": {"X": 5}} done') == {"dues": {"X": 5}}


def test_prompt_includes_every_document_but_not_metadata(tmp_path):
    inst = make_instance("vendor_dues", "public", 0)
    write_workspace(inst, tmp_path)
    prompt = claude_agent.build_prompt(tmp_path)
    for name in inst.files:
        assert f'path="{name}"' in prompt
    assert 'path="task.json"' not in prompt
