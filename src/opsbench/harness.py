"""Evaluation harness: run any agent command against OpsBench instances.

For every instance the harness:

1. writes the workspace (documents, ``TASK.md``, ``task.json``) into a fresh
   temporary directory; the ground truth is never written there;
2. runs the agent command with that directory as its working directory, a
   scrubbed environment and a wall-clock timeout;
3. reads ``answer.json`` from the directory, grades it, optionally keeps a copy of
   the raw answer, and deletes the directory.

Process isolation here is a clean directory plus a separate process. It is not a
security sandbox: for untrusted agents, run the harness inside a container with
networking disabled (see the README).
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import tempfile
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from opsbench.core import ANSWER_FILE, Instance
from opsbench.registry import get_family

# Variables passed through to the agent. Everything else is dropped so that an
# agent cannot read harness state; agents that call an API get their key via
# --pass-env.
_BASE_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT", "PYTHONPATH", "VIRTUAL_ENV")


@dataclass
class RunResult:
    instance_id: str
    family: str
    difficulty: int
    score: float
    passed: bool
    seconds: float
    error: str | None
    grade: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "instance_id": self.instance_id,
            "family": self.family,
            "difficulty": self.difficulty,
            "score": self.score,
            "passed": self.passed,
            "seconds": round(self.seconds, 3),
            "error": self.error,
            "grade": self.grade,
        }


def write_workspace(instance: Instance, directory: Path) -> None:
    for rel, text in instance.workspace().items():
        path = directory / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def read_workspace(directory: Path) -> dict[str, str]:
    """Inverse of :func:`write_workspace` (used by the reference agent)."""
    files: dict[str, str] = {}
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            files[path.relative_to(directory).as_posix()] = path.read_text(encoding="utf-8")
    return files


def agent_env(pass_env: Iterable[str] = ()) -> dict[str, str]:
    env = {k: os.environ[k] for k in (*_BASE_ENV, *pass_env) if k in os.environ}
    env["OPSBENCH"] = "1"
    return env


def run_instance(
    instance: Instance,
    command: str,
    timeout: float = 300.0,
    pass_env: Iterable[str] = (),
    log_dir: Path | None = None,
    answer_dir: Path | None = None,
) -> RunResult:
    family = get_family(instance.family)
    started = time.monotonic()
    error: str | None = None
    answer: Any = None
    with tempfile.TemporaryDirectory(prefix=f"opsbench-{instance.instance_id}-") as tmp:
        workdir = Path(tmp)
        write_workspace(instance, workdir)
        try:
            proc = subprocess.run(
                shlex.split(command),
                cwd=workdir,
                env=agent_env(pass_env),
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            if log_dir is not None:
                log_dir.mkdir(parents=True, exist_ok=True)
                (log_dir / f"{instance.instance_id}.log").write_text(
                    f"$ {command}\n[exit {proc.returncode}]\n--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}\n",
                    encoding="utf-8",
                )
            if proc.returncode != 0:
                error = f"agent exited with status {proc.returncode}"
        except subprocess.TimeoutExpired:
            error = f"agent timed out after {timeout:g}s"
        except OSError as exc:
            error = f"could not start agent: {exc}"
        answer_path = workdir / ANSWER_FILE
        if answer_dir is not None and answer_path.is_file():
            # Keep the raw answer (even an invalid one) so a failure can be explained later.
            answer_dir.mkdir(parents=True, exist_ok=True)
            (answer_dir / f"{instance.instance_id}.json").write_bytes(answer_path.read_bytes())
        if error is None:
            if not answer_path.exists():
                error = f"agent did not write {ANSWER_FILE}"
            else:
                try:
                    answer = json.loads(answer_path.read_text(encoding="utf-8"))
                except json.JSONDecodeError as exc:
                    error = f"{ANSWER_FILE} is not valid JSON: {exc}"
    seconds = time.monotonic() - started
    if error is not None:
        grade = {"score": 0.0, "passed": False, "error": error, "checks": []}
    else:
        grade = family.grade(answer, instance.truth).to_dict()
        error = grade["error"]
    return RunResult(
        instance_id=instance.instance_id,
        family=instance.family,
        difficulty=instance.difficulty,
        score=float(grade["score"]),
        passed=bool(grade["passed"]),
        seconds=seconds,
        error=error,
        grade=grade,
    )


def summarise(results: list[RunResult]) -> dict[str, Any]:
    def block(rows: list[RunResult]) -> dict[str, Any]:
        n = len(rows)
        return {
            "instances": n,
            "mean_score": round(sum(r.score for r in rows) / n, 4) if n else 0.0,
            "pass_rate": round(sum(r.passed for r in rows) / n, 4) if n else 0.0,
            "errors": sum(r.error is not None for r in rows),
        }

    by_family: dict[str, list[RunResult]] = {}
    by_difficulty: dict[int, list[RunResult]] = {}
    for r in results:
        by_family.setdefault(r.family, []).append(r)
        by_difficulty.setdefault(r.difficulty, []).append(r)
    return {
        "overall": block(results),
        "by_family": {k: block(v) for k, v in sorted(by_family.items())},
        "by_difficulty": {str(k): block(v) for k, v in sorted(by_difficulty.items())},
    }


def format_summary(summary: dict[str, Any]) -> str:
    lines = [f"{'family':<22} {'n':>4} {'mean score':>11} {'pass rate':>10} {'errors':>7}", "-" * 58]
    for name, b in summary["by_family"].items():
        lines.append(f"{name:<22} {b['instances']:>4} {b['mean_score']:>11.3f} {b['pass_rate']:>10.1%} {b['errors']:>7}")
    lines.append("-" * 58)
    o = summary["overall"]
    lines.append(f"{'overall':<22} {o['instances']:>4} {o['mean_score']:>11.3f} {o['pass_rate']:>10.1%} {o['errors']:>7}")
    return "\n".join(lines)
