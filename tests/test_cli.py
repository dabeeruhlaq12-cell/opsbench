from __future__ import annotations

import pytest

from opsbench.cli import main


def test_list(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["list"])
    assert exc.value.code == 0
    assert "three_way_match" in capsys.readouterr().out


def test_verify_subset(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["verify", "--family", "project_schedule", "--per-family", "3"])
    assert exc.value.code == 0
    assert "OK" in capsys.readouterr().out


def test_show_writes_workspace(tmp_path):
    with pytest.raises(SystemExit):
        main(["show", "dispatch_planning-public-001", "--out", str(tmp_path)])
    assert (tmp_path / "TASK.md").exists() and (tmp_path / "task.json").exists()


def test_run_reference_agent(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "run",
                "--agent",
                "{python} -m opsbench.agents.reference",
                "--family",
                "crew_rostering",
                "--per-family",
                "2",
                "--out",
                str(tmp_path),
            ]
        )
    assert exc.value.code == 0
    assert (tmp_path / "results.jsonl").exists() and (tmp_path / "summary.json").exists()
