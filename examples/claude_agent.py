"""Example agent: a single-shot Claude call over the whole workspace.

This is a minimal adapter showing how to plug a model into OpsBench. It reads
every file in the workspace, sends them in one message, and writes the JSON
object from the reply to ``answer.json``. It does no tool use and no retries,
so treat its scores as a floor for what a model can do, not a ceiling.

Usage (needs ``pip install anthropic`` and an API key):

    export ANTHROPIC_API_KEY=...
    export OPSBENCH_MODEL=<model id>
    opsbench run --agent "{python} examples/claude_agent.py" \
        --pass-env ANTHROPIC_API_KEY --pass-env OPSBENCH_MODEL --out results/claude

The harness runs the command inside each workspace, so give the script's path
relative to where you start ``opsbench run`` or as an absolute path.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

SYSTEM = (
    "You are an operations analyst. Read the task and every document carefully, "
    "do the arithmetic exactly, and reply with only the JSON object the task asks for."
)


def build_prompt(workdir: Path) -> str:
    parts = []
    task = (workdir / "TASK.md").read_text(encoding="utf-8")
    for path in sorted(workdir.rglob("*")):
        rel = path.relative_to(workdir).as_posix()
        if path.is_file() and rel not in ("TASK.md", "task.json", "answer.json"):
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
        print("pip install anthropic to use this example", file=sys.stderr)
        return 2
    model = os.environ.get("OPSBENCH_MODEL")
    if not model:
        print("set OPSBENCH_MODEL to the model id you want to evaluate", file=sys.stderr)
        return 2
    workdir = Path.cwd()
    client = anthropic.Anthropic()
    reply = client.messages.create(
        model=model,
        max_tokens=8000,
        system=SYSTEM,
        messages=[{"role": "user", "content": build_prompt(workdir)}],
    )
    text = "".join(block.text for block in reply.content if getattr(block, "type", "") == "text")
    (workdir / "answer.json").write_text(json.dumps(extract_json(text), indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
