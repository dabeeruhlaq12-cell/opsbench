"""Example agent: a single-shot Claude call over the whole workspace.

This file is kept so that existing commands keep working. The adapter now lives in
the package as :mod:`opsbench.agents.claude_api`; prefer::

    opsbench run --agent "{python} -m opsbench.agents.claude_api" \
        --pass-env ANTHROPIC_API_KEY --pass-env OPSBENCH_MODEL --out results/claude

The Claude Code plugin in ``plugins/opsbench`` wraps the same agent with setup,
cost estimates and failure reports.
"""

from __future__ import annotations

from opsbench.agents.claude_api import SYSTEM, build_prompt, extract_json, main

__all__ = ["SYSTEM", "build_prompt", "extract_json", "main"]

if __name__ == "__main__":
    raise SystemExit(main())
