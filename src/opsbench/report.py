"""Planning and reporting helpers behind ``opsbench plan`` and ``opsbench report``.

``plan`` says what a run would cover before any model is called: how many
instances, at which difficulty, and roughly how much text the agent will read.

``report`` turns a results folder written by ``opsbench run --out`` into something
a person can act on: scores by family, tokens and cost added up from the agents'
usage lines, and for every instance below 1.0 the checks it failed with the
expected and actual values the grader recorded.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from opsbench.agents.usage import parse_usage
from opsbench.core import Instance
from opsbench.harness import format_summary

# A rough rule for English text with many numbers. Good enough to size a run,
# not a substitute for the token counts the API reports.
CHARS_PER_TOKEN = 4.0


# --------------------------------------------------------------------------- plan


def estimate_tokens(instance: Instance) -> int:
    chars = sum(len(text) for text in instance.workspace().values())
    return int(chars / CHARS_PER_TOKEN) + 1


def plan(instances: Iterable[Instance]) -> dict[str, Any]:
    rows: dict[str, dict[str, Any]] = {}
    total_instances = 0
    total_tokens = 0
    for inst in instances:
        tokens = estimate_tokens(inst)
        row = rows.setdefault(inst.family, {"instances": 0, "difficulties": Counter(), "approx_input_tokens": 0})
        row["instances"] += 1
        row["difficulties"][inst.difficulty] += 1
        row["approx_input_tokens"] += tokens
        total_instances += 1
        total_tokens += tokens
    for row in rows.values():
        row["difficulties"] = {str(k): v for k, v in sorted(row["difficulties"].items())}
    return {
        "instances": total_instances,
        "approx_input_tokens": total_tokens,
        "chars_per_token": CHARS_PER_TOKEN,
        "by_family": dict(sorted(rows.items())),
    }


def format_plan(p: dict[str, Any]) -> str:
    lines = [f"{'family':<22} {'n':>4} {'difficulty 1/2/3':>17} {'~input tokens':>14}", "-" * 60]
    for name, row in p["by_family"].items():
        d = row["difficulties"]
        mix = "/".join(str(d.get(str(k), 0)) for k in (1, 2, 3))
        lines.append(f"{name:<22} {row['instances']:>4} {mix:>17} {row['approx_input_tokens']:>14,}")
    lines.append("-" * 60)
    lines.append(f"{'total':<22} {p['instances']:>4} {'':>17} {p['approx_input_tokens']:>14,}")
    lines.append(
        f"\nToken counts are estimates (about {p['chars_per_token']:g} characters per token) of the documents and "
        "TASK.md the agent must read once. A single-call agent sends about this much; an agent with a tool loop "
        "(such as Claude Code) re-reads context on every turn and uses several times more."
    )
    return "\n".join(lines)


# ------------------------------------------------------------------------- report


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def load_results(results_dir: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    summary_path = results_dir / "summary.json"
    results_path = results_dir / "results.jsonl"
    if not results_path.is_file():
        raise FileNotFoundError(f"{results_path} not found; was this folder written by `opsbench run --out`?")
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else {}
    return summary, _read_jsonl(results_path)


def usage_totals(results_dir: Path) -> dict[str, Any]:
    """Add up the usage lines that model-backed agents printed to their logs."""
    totals: dict[str, float] = {}
    instances_with_usage = 0
    logs = sorted((results_dir / "logs").glob("*.log")) if (results_dir / "logs").is_dir() else []
    for log in logs:
        records = parse_usage(log.read_text(encoding="utf-8", errors="replace"))
        if records:
            instances_with_usage += 1
        for rec in records:
            for key in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "cost_usd"):
                value = rec.get(key)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    totals[key] = totals.get(key, 0) + value
    return {"instances_with_usage": instances_with_usage, "logs": len(logs), **totals}


def _failed_checks(row: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in row.get("grade", {}).get("checks", []) if not c.get("ok")]


def _check_group(name: str) -> str:
    """``dues:Prime Utsav`` and ``dues:Delux`` are the same kind of check."""
    return name.split(":", 1)[0]


def build_report(results_dir: Path) -> dict[str, Any]:
    summary, rows = load_results(results_dir)
    failures = []
    common: dict[str, Counter[str]] = {}
    for row in rows:
        if row.get("passed"):
            continue
        failed = _failed_checks(row)
        failures.append(
            {
                "instance_id": row["instance_id"],
                "family": row["family"],
                "difficulty": row.get("difficulty"),
                "score": row.get("score", 0.0),
                "error": row.get("error"),
                "failed_checks": failed,
            }
        )
        counter = common.setdefault(row["family"], Counter())
        if row.get("error"):
            counter[f"error: {row['error']}"] += 1
        for check in failed:
            counter[_check_group(check["name"])] += 1
    failures.sort(key=lambda f: (f["family"], f["score"], f["instance_id"]))
    return {
        "results_dir": str(results_dir),
        "agent": summary.get("agent"),
        "split": summary.get("split"),
        "summary": {k: summary[k] for k in ("overall", "by_family", "by_difficulty") if k in summary},
        "usage": usage_totals(results_dir),
        "failures": failures,
        "common_failures": {fam: dict(c.most_common()) for fam, c in sorted(common.items())},
    }


def _format_usage(usage: dict[str, Any]) -> str:
    if not usage.get("instances_with_usage"):
        return "Usage: no token counts in the agent logs (agents that call a model print them; baselines don't)."
    parts = []
    for key, label in (
        ("input_tokens", "input tokens"),
        ("output_tokens", "output tokens"),
        ("cache_read_input_tokens", "cache-read tokens"),
        ("cache_creation_input_tokens", "cache-write tokens"),
    ):
        if key in usage:
            parts.append(f"{int(usage[key]):,} {label}")
    if "cost_usd" in usage:
        parts.append(f"${usage['cost_usd']:.4f} reported cost")
    return f"Usage ({usage['instances_with_usage']} of {usage['logs']} instances reported): " + ", ".join(parts)


def format_report(rep: dict[str, Any], max_failures: int = 30) -> str:
    out = [f"OpsBench results: {rep['results_dir']}"]
    if rep.get("agent"):
        out.append(f"agent: {rep['agent']}")
    if rep.get("summary"):
        out += ["", format_summary(rep["summary"])]
    out += ["", _format_usage(rep["usage"])]
    failures = rep["failures"]
    if not failures:
        out += ["", "Every instance scored 1.0."]
        return "\n".join(out)
    out += ["", f"Instances below 1.0: {len(failures)}"]
    for f in failures[:max_failures]:
        out.append(f"\n  {f['instance_id']}  (difficulty {f['difficulty']})  score {f['score']:.3f}")
        if f["error"]:
            out.append(f"    error: {f['error']}")
        for c in f["failed_checks"][:8]:
            detail = f": {c['detail']}" if c.get("detail") else ""
            out.append(f"    - {c['name']}{detail}")
        if len(f["failed_checks"]) > 8:
            out.append(f"    ... and {len(f['failed_checks']) - 8} more failed checks")
    if len(failures) > max_failures:
        out.append(f"\n  ... {len(failures) - max_failures} more; use --json for all of them")
    out += ["", "Most frequent failures by family:"]
    for fam, counts in rep["common_failures"].items():
        top = ", ".join(f"{name} x{n}" for name, n in list(counts.items())[:4])
        out.append(f"  {fam:<22} {top}")
    return "\n".join(out)


def instance_detail(results_dir: Path, instance_id: str) -> dict[str, Any]:
    _, rows = load_results(results_dir)
    matches = [r for r in rows if r["instance_id"] == instance_id]
    if not matches:
        raise KeyError(f"{instance_id} is not in {results_dir / 'results.jsonl'}")
    row = matches[0]
    answer_path = results_dir / "answers" / f"{instance_id}.json"
    log_path = results_dir / "logs" / f"{instance_id}.log"
    return {
        "instance_id": instance_id,
        "family": row["family"],
        "difficulty": row.get("difficulty"),
        "score": row.get("score"),
        "passed": row.get("passed"),
        "error": row.get("error"),
        "failed_checks": _failed_checks(row),
        "passed_checks": sum(1 for c in row.get("grade", {}).get("checks", []) if c.get("ok")),
        "answer_file": str(answer_path) if answer_path.is_file() else None,
        "log_file": str(log_path) if log_path.is_file() else None,
        "usage": parse_usage(log_path.read_text(encoding="utf-8", errors="replace")) if log_path.is_file() else [],
    }


def format_instance_detail(d: dict[str, Any], workspace: str | None = None) -> str:
    out = [
        f"{d['instance_id']}  family {d['family']}  difficulty {d['difficulty']}  score {d['score']:.3f}",
        f"passed checks: {d['passed_checks']}, failed checks: {len(d['failed_checks'])}",
    ]
    if d["error"]:
        out.append(f"error: {d['error']}")
    for c in d["failed_checks"]:
        detail = f": {c['detail']}" if c.get("detail") else ""
        out.append(f"  - {c['name']} (weight {c['weight']:g}, earned {c['earned']:g}){detail}")
    out.append(f"agent answer: {d['answer_file'] or 'not saved (the agent wrote no answer.json)'}")
    out.append(f"agent log:    {d['log_file'] or 'not saved'}")
    if workspace:
        out.append(f"workspace:    {workspace}  (the documents and TASK.md the agent was given)")
    return "\n".join(out)
