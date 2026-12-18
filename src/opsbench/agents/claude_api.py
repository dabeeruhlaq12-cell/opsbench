"""Single-call Claude agent over the Messages API.

Reads every file in the workspace, sends them in one message, and writes the JSON
object from the reply to ``answer.json``. It does no tool use and no retries
beyond the SDK's own, so treat its scores as a floor for what a model can do, not
a ceiling.

Configuration comes from the environment (pass it through the harness with
``--pass-env``):

* ``ANTHROPIC_API_KEY`` (required): read by the ``anthropic`` SDK.
* ``OPSBENCH_MODEL`` (required): the model id to evaluate.
* ``OPSBENCH_MAX_TOKENS`` (optional, default 8000): reply budget.

Usage::

    pip install "opsbench[claude]"
    opsbench run --agent "{python} -m opsbench.agents.claude_api" \\
        --pass-env ANTHROPIC_API_KEY --pass-env OPSBENCH_MODEL --out results/claude
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

from opsbench.agents.usage import format_usage
from opsbench.core import ANSWER_FILE, META_FILE, TASK_FILE

SYSTEM = (
    "You are an operations analyst. Read the task and every document carefully, "
    "do the arithmetic exactly, and reply with only the JSON object the task asks for."
)
DEFAULT_MAX_TOKENS = 8000


def build_prompt(workdir: Path) -> str:
    parts = []
    task = (workdir / TASK_FILE).read_text(encoding="utf-8")
    for path in sorted(workdir.rglob("*")):
        rel = path.relative_to(workdir).as_posix()
        if path.is_file() and rel not in (TASK_FILE, META_FILE, ANSWER_FILE):
            parts.append(f'<document path="{rel}">\n{path.read_text(encoding="utf-8")}\n</document>')
    return task + "\n\n" + "\n\n".join(parts) + "\n\nReply with the JSON object only."


def extract_json(text: str) -> object:
    """Take the JSON from a fenced block if present, else the outermost braces."""
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    candidate = fenced.group(1) if fenced else text[text.find("{") : text.rfind("}") + 1]
    return json.loads(candidate)


def main() -> int:
    try:
        import anthropic
    except ImportError:
        print('the claude_api agent needs the Anthropic SDK: pip install "opsbench[claude]"', file=sys.stderr)
        return 2
    model = os.environ.get("OPSBENCH_MODEL")
    if not model:
        print("set OPSBENCH_MODEL to the model id you want to evaluate", file=sys.stderr)
        return 2
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set in the agent's environment (pass it with --pass-env)", file=sys.stderr)
        return 2
    max_tokens = int(os.environ.get("OPSBENCH_MAX_TOKENS", DEFAULT_MAX_TOKENS))
    workdir = Path.cwd()
    client = anthropic.Anthropic()
    reply = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=SYSTEM,
        messages=[{"role": "user", "content": build_prompt(workdir)}],
    )
    usage = getattr(reply, "usage", None)
    print(
        format_usage(
            agent="claude_api",
            model=getattr(reply, "model", model),
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
            stop_reason=getattr(reply, "stop_reason", None),
        ),
        flush=True,
    )
    text = "".join(block.text for block in reply.content if getattr(block, "type", "") == "text")
    try:
        answer = extract_json(text)
    except json.JSONDecodeError:
        print("the reply did not contain a JSON object; first 500 characters:\n" + text[:500], file=sys.stderr)
        return 1
    (workdir / ANSWER_FILE).write_text(json.dumps(answer, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
