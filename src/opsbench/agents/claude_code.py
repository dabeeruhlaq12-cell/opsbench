"""Claude Code as the agent: a headless ``claude -p`` session inside each workspace.

Unlike :mod:`opsbench.agents.claude_api`, this agent can read the documents one at
a time, take notes and revise, because Claude Code runs its own tool loop. It is
limited to file tools (``Read``, ``Write``, ``Edit``, ``Glob``, ``Grep``): no shell,
no web, and no MCP servers, so scores reflect reading and reasoning over the
documents rather than access to outside tools.

It uses whatever login the ``claude`` command already has (a Claude subscription
or ``ANTHROPIC_API_KEY`` if you pass it through with ``--pass-env``).

Configuration from the environment:

* ``OPSBENCH_MODEL`` (optional): passed as ``--model``.
* ``OPSBENCH_CLAUDE_BIN`` (optional, default ``claude``): the Claude Code executable.
* ``OPSBENCH_CLAUDE_MAX_BUDGET_USD`` (optional): passed as ``--max-budget-usd`` per instance.

Usage::

    opsbench run --agent "{python} -m opsbench.agents.claude_code" \\
        --pass-env OPSBENCH_MODEL --timeout 900 --out results/claude-code
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

from opsbench.agents.usage import format_usage
from opsbench.core import ANSWER_FILE, TASK_FILE

TOOLS = "Read,Write,Edit,Glob,Grep"

PROMPT = (
    f"You are working in a folder of business documents. Read {TASK_FILE} first, then every document it "
    "refers to. Follow the task's rules exactly and do the arithmetic carefully. When you are done, write the "
    f"answer as a single JSON object to {ANSWER_FILE} in this folder, in exactly the schema {TASK_FILE} gives. "
    "Do not ask questions; nobody will answer them."
)


def build_command(claude_bin: str, model: str | None, max_budget: str | None) -> list[str]:
    cmd = [
        claude_bin,
        "-p",
        PROMPT,
        "--output-format",
        "json",
        "--tools",
        TOOLS,
        "--allowedTools",
        TOOLS,
        "--permission-mode",
        "acceptEdits",
        "--strict-mcp-config",
        "--no-session-persistence",
    ]
    if model:
        cmd += ["--model", model]
    if max_budget:
        cmd += ["--max-budget-usd", max_budget]
    return cmd


def main() -> int:
    claude_bin = os.environ.get("OPSBENCH_CLAUDE_BIN", "claude")
    resolved = shutil.which(claude_bin)
    if resolved is None:
        print(f"could not find the Claude Code executable {claude_bin!r} on PATH", file=sys.stderr)
        return 2
    cmd = build_command(resolved, os.environ.get("OPSBENCH_MODEL"), os.environ.get("OPSBENCH_CLAUDE_MAX_BUDGET_USD"))
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    sys.stderr.write(proc.stderr)
    try:
        result = json.loads(proc.stdout)
    except json.JSONDecodeError:
        result = None
    if isinstance(result, dict):
        usage = result.get("usage") or {}
        print(
            format_usage(
                agent="claude_code",
                model=os.environ.get("OPSBENCH_MODEL"),
                input_tokens=usage.get("input_tokens"),
                output_tokens=usage.get("output_tokens"),
                cache_read_input_tokens=usage.get("cache_read_input_tokens"),
                cache_creation_input_tokens=usage.get("cache_creation_input_tokens"),
                cost_usd=result.get("total_cost_usd"),
                turns=result.get("num_turns"),
                is_error=result.get("is_error"),
            ),
            flush=True,
        )
        final = result.get("result")
        if isinstance(final, str) and final.strip():
            print("--- final message ---\n" + final.strip()[:2000])
    else:
        print(proc.stdout[:2000])
    if proc.returncode != 0:
        print(f"claude exited with status {proc.returncode}", file=sys.stderr)
        return proc.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
