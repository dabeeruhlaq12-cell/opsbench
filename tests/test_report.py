from __future__ import annotations

import json
import sys

import pytest

from opsbench.agents.usage import format_usage
from opsbench.cli import main
from opsbench.report import build_report, format_report, instance_detail, plan
from opsbench.splits import iter_instances

# An agent that solves the task, then adds ₹100 to the first contractor's dues
# and prints a usage line, so the report has a known failure and known usage.
OFF_BY_100 = """
import json, subprocess, sys
subprocess.run([sys.executable, "-m", "opsbench.agents.reference"], check=True)
answer = json.load(open("answer.json"))
first = sorted(answer["dues"])[0]
answer["dues"][first] += 100
json.dump(answer, open("answer.json", "w"))
print({usage!r})
"""


@pytest.fixture
def results_dir(tmp_path):
    agent = tmp_path / "agent.py"
    agent.write_text(OFF_BY_100.format(usage=format_usage(input_tokens=1000, output_tokens=50, cost_usd=0.01)))
    out = tmp_path / "results"
    with pytest.raises(SystemExit) as exc:
        main(["run", "--agent", f"{sys.executable} {agent}", "--family", "vendor_dues", "--per-family", "2", "--out", str(out)])
    assert exc.value.code == 0
    return out


def test_plan_counts_and_difficulties():
    p = plan(iter_instances("public", ["gst_audit", "vendor_dues"], 3))
    assert p["instances"] == 6
    assert p["by_family"]["gst_audit"]["difficulties"] == {"1": 1, "2": 1, "3": 1}
    assert p["approx_input_tokens"] > 1000


def test_run_keeps_answers_and_writes_results_incrementally(results_dir):
    rows = [json.loads(line) for line in (results_dir / "results.jsonl").read_text().splitlines()]
    assert len(rows) == 2
    for row in rows:
        assert (results_dir / "answers" / f"{row['instance_id']}.json").is_file()


def test_report_lists_failed_checks_and_usage(results_dir):
    rep = build_report(results_dir)
    assert rep["usage"]["input_tokens"] == 2000 and rep["usage"]["cost_usd"] == pytest.approx(0.02)
    assert len(rep["failures"]) == 2
    failed = rep["failures"][0]["failed_checks"]
    assert any(c["name"].startswith("dues:") and "expected" in c["detail"] for c in failed)
    assert rep["common_failures"]["vendor_dues"]["dues"] == 2
    text = format_report(rep)
    assert "Instances below 1.0: 2" in text and "2,000 input tokens" in text and "$0.0200" in text


def test_report_instance_detail_and_workspace(results_dir, tmp_path, capsys):
    detail = instance_detail(results_dir, "vendor_dues-public-000")
    assert detail["answer_file"] and detail["failed_checks"]
    ws = tmp_path / "ws"
    with pytest.raises(SystemExit) as exc:
        main(["report", str(results_dir), "--instance", "vendor_dues-public-000", "--workspace", str(ws)])
    assert exc.value.code == 0
    assert (ws / "TASK.md").is_file() and not (ws / "answer.json").exists()
    assert "workspace:" in capsys.readouterr().out


def test_report_errors_are_clear(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        main(["report", str(tmp_path)])
    assert exc.value.code == 2
    assert "results.jsonl" in capsys.readouterr().err


def test_report_all_passing(tmp_path):
    out = tmp_path / "ref"
    with pytest.raises(SystemExit):
        main(["run", "--agent", "{python} -m opsbench.agents.reference", "--family", "gst_audit", "--per-family", "1", "--out", str(out)])
    assert "Every instance scored 1.0." in format_report(build_report(out))
