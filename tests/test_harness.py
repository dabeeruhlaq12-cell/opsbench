from __future__ import annotations

import json
import sys

import pytest

from opsbench.harness import run_instance, summarise
from opsbench.registry import FAMILIES
from opsbench.splits import make_instance

PY = sys.executable


@pytest.mark.parametrize("family_id", [f.id for f in FAMILIES])
def test_reference_agent_passes_through_harness(family_id):
    result = run_instance(make_instance(family_id, "public", 2), f"{PY} -m opsbench.agents.reference", timeout=60)
    assert result.passed, result.grade


def test_null_agent_scores_zero():
    result = run_instance(make_instance("three_way_match", "public", 0), f"{PY} -m opsbench.agents.null", timeout=60)
    assert result.score == 0.0 and not result.passed


def test_missing_answer_is_an_error():
    result = run_instance(make_instance("vendor_dues", "public", 0), f"{PY} -c pass", timeout=60)
    assert result.error and "did not write" in result.error


def test_invalid_json_is_an_error():
    cmd = f"{PY} -c \"open('answer.json','w').write('not json')\""
    result = run_instance(make_instance("vendor_dues", "public", 0), cmd, timeout=60)
    assert result.error and "not valid JSON" in result.error


def test_timeout_is_enforced():
    result = run_instance(make_instance("vendor_dues", "public", 0), f'{PY} -c "import time; time.sleep(5)"', timeout=0.5)
    assert result.error and "timed out" in result.error


def test_agent_sees_only_workspace_files(tmp_path):
    inst = make_instance("rental_inventory", "public", 0)
    script = tmp_path / "ls_agent.py"
    script.write_text(
        "import json, os\n"
        "names = sorted(os.path.relpath(os.path.join(r, f)) for r, _, fs in os.walk('.') for f in fs)\n"
        "print('LISTING=' + json.dumps(names))\n"
        "open('answer.json', 'w').write('{}')\n"
    )
    run_instance(inst, f"{PY} {script}", timeout=60, log_dir=tmp_path / "logs")
    log = (tmp_path / "logs" / f"{inst.instance_id}.log").read_text()
    listing = json.loads(log.split("LISTING=", 1)[1].splitlines()[0])
    assert set(listing) == set(inst.workspace())


def test_summary_aggregates():
    results = [run_instance(make_instance("gst_audit", "public", i), f"{PY} -m opsbench.agents.reference", timeout=60) for i in range(2)]
    s = summarise(results)
    assert s["overall"]["instances"] == 2 and s["overall"]["pass_rate"] == 1.0
