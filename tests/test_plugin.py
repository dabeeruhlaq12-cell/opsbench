"""The Claude Code plugin in ``plugins/opsbench``: manifests, skills and launcher.

The launcher is exercised end to end with the reference agent and, for the API
path, with a stand-in ``anthropic`` package on PYTHONPATH, so no network access
or real key is needed. ``claude plugin validate`` runs in CI, not here.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

import opsbench

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "opsbench"
SCRIPT = PLUGIN / "scripts" / "opsbench_plugin.py"

spec = importlib.util.spec_from_file_location("opsbench_plugin", SCRIPT)
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)

FAKE_KEY = "sk-ant-test-0000-THIS-IS-NOT-A-REAL-KEY"


def frontmatter(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), path
    return text.split("---\n", 2)[1]


# ------------------------------------------------------------------- manifests


def test_marketplace_points_at_the_plugin():
    market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
    assert market["name"] == "opsbench" and market["owner"]["name"]
    (entry,) = market["plugins"]
    assert entry["name"] == "opsbench"
    assert (ROOT / entry["source"]).resolve() == PLUGIN.resolve()


def test_versions_agree():
    manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())
    assert manifest["name"] == "opsbench"
    assert manifest["version"] == opsbench.__version__ == launcher.PLUGIN_VERSION
    # Pinned to a full commit SHA; CI downloads it and checks its version.
    assert re.fullmatch(r"https://github\.com/dabeeruhlaq12-cell/opsbench/archive/[0-9a-f]{40}\.tar\.gz", launcher.DEFAULT_SOURCE)
    assert re.search(rf'^version = "{re.escape(opsbench.__version__)}"$', (ROOT / "pyproject.toml").read_text(), re.M)
    assert re.search(rf"^version: {re.escape(opsbench.__version__)}$", (ROOT / "CITATION.cff").read_text(), re.M)
    assert launcher.version_tuple(opsbench.__version__) >= launcher.MIN_OPSBENCH


@pytest.mark.parametrize("name", ["run", "explain", "setup"])
def test_skills_are_well_formed(name):
    path = PLUGIN / "skills" / name / "SKILL.md"
    meta = frontmatter(path)
    assert re.search(r"^description: .{20,}", meta, re.M)
    body = path.read_text()
    for rel in re.findall(r"\$\{CLAUDE_PLUGIN_ROOT\}/([\w./-]+)", body):
        assert (PLUGIN / rel).is_file(), rel
    # Pre-approved commands must be read-only ones: never setup or run.
    for allowed in re.findall(r"opsbench_plugin\.py\" (\w+) \*", meta):
        assert allowed in {"doctor", "plan", "report"}


def test_skills_that_spend_or_install_are_user_only():
    for name in ("run", "setup"):
        assert re.search(r"^disable-model-invocation: true$", frontmatter(PLUGIN / "skills" / name / "SKILL.md"), re.M)


# -------------------------------------------------------------------- launcher


def run_launcher(args, capfd):
    code = launcher.main(args)
    out = capfd.readouterr()
    return code, out.out, out.err


@pytest.fixture
def base(tmp_path):
    return ["--python", sys.executable, "--data-dir", str(tmp_path / "data"), "--results-root", str(tmp_path / "results")]


def test_doctor_reports_names_never_values(base, capfd, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("OPSBENCH_ANTHROPIC_API_KEY", FAKE_KEY)
    code, out, _ = run_launcher(["doctor", "--json", *base], capfd)
    info = json.loads(out)
    assert code == 0 and info["opsbench_ok"] and info["api_key"] == "OPSBENCH_ANTHROPIC_API_KEY"
    code, out, _ = run_launcher(["doctor", *base], capfd)
    assert FAKE_KEY not in out and "found in $OPSBENCH_ANTHROPIC_API_KEY" in out


def test_missing_install_points_to_setup(tmp_path, capfd, monkeypatch):
    monkeypatch.delenv("OPSBENCH_PYTHON", raising=False)
    code, _, err = run_launcher(["plan", "--data-dir", str(tmp_path)], capfd)
    assert code == 2 and "/opsbench:setup" in err


def test_plan(base, capfd):
    code, out, _ = run_launcher(["plan", "--family", "gst_audit", *base], capfd)
    assert code == 0 and "gst_audit" in out and "1/1/1" in out


def test_reference_run_end_to_end(base, tmp_path, capfd):
    code, out, _ = run_launcher(["run", "--agent", "reference", "--family", "project_schedule", "--per-family", "2", *base], capfd)
    assert code == 0, out
    root = tmp_path / "results"
    assert (root / ".gitignore").read_text().strip().endswith("*")
    (run_dir,) = [p for p in root.iterdir() if p.is_dir()]
    meta = json.loads((run_dir / "run.json").read_text())
    assert meta["agent"] == "reference" and meta["split"] == "public" and meta["exit_status"] == 0
    assert "Every instance scored 1.0." in out
    code, out, _ = run_launcher(["report", *base], capfd)
    assert code == 0 and "agent reference" in out


def test_api_run_needs_model_and_key(base, capfd, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPSBENCH_ANTHROPIC_API_KEY", raising=False)
    code, _, err = run_launcher(["run", "--agent", "api", *base], capfd)
    assert code == 2 and "--model" in err
    code, _, err = run_launcher(["run", "--agent", "api", "--model", "m", *base], capfd)
    assert code == 2 and "API key" in err and "Never paste" in err


def test_hidden_split_is_not_reachable(base, capfd):
    with pytest.raises(SystemExit):
        launcher.main(["run", "--agent", "reference", "--split", "hidden", *base])
    assert "unrecognized arguments: --split" in capfd.readouterr().err


FAKE_ANTHROPIC = '''
"""Stand-in for the anthropic SDK: checks the key it was given, then answers with the reference solution."""
import json, os, subprocess, sys, types
__version__ = "0.0-test"
EXPECTED = {key!r}

class _Messages:
    def create(self, **kwargs):
        assert os.environ.get("ANTHROPIC_API_KEY") == EXPECTED, "key was not passed through"
        subprocess.run([sys.executable, "-m", "opsbench.agents.reference"], check=True)
        text = open("answer.json").read()
        os.remove("answer.json")
        return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text=text)],
                                     usage=types.SimpleNamespace(input_tokens=100, output_tokens=10),
                                     model=kwargs["model"], stop_reason="end_turn")

class Anthropic:
    def __init__(self):
        self.messages = _Messages()
'''


def test_api_run_with_plugin_key(base, tmp_path, capfd, monkeypatch):
    fake = tmp_path / "fakemods" / "anthropic"
    fake.mkdir(parents=True)
    (fake / "__init__.py").write_text(FAKE_ANTHROPIC.format(key=FAKE_KEY))
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "fakemods"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("OPSBENCH_ANTHROPIC_API_KEY", FAKE_KEY)
    args = ["run", "--agent", "api", "--model", "test-model", "--family", "dispatch_planning", "--per-family", "1", *base]

    code, out, _ = run_launcher(args, capfd)
    assert code == 3 and "Nothing was run" in out
    assert not any((tmp_path / "results").glob("*/results.jsonl"))

    code, out, _ = run_launcher([*args, "--yes"], capfd)
    assert code == 0, out
    assert "100 input tokens" in out and "Every instance scored 1.0." in out
    (run_dir,) = [p for p in (tmp_path / "results").iterdir() if p.is_dir()]
    meta = json.loads((run_dir / "run.json").read_text())
    assert meta["model"] == "test-model" and "ANTHROPIC_API_KEY" in meta["passed_env"]
    for path in run_dir.rglob("*"):
        if path.is_file():
            assert FAKE_KEY not in path.read_text(errors="replace"), path
