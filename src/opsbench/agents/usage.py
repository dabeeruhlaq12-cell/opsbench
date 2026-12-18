"""A one-line usage record that model-backed agents print to stdout.

The harness keeps each agent's stdout in ``logs/<instance>.log`` when ``--out`` is
given, so ``opsbench report`` can add up tokens and cost across a run without
the agents needing any extra plumbing. The record never contains secrets.
"""

from __future__ import annotations

import json
from typing import Any

MARKER = "OPSBENCH_USAGE "


def format_usage(**fields: Any) -> str:
    """Render one usage line, dropping fields that are ``None``."""
    clean = {k: v for k, v in fields.items() if v is not None}
    return MARKER + json.dumps(clean, sort_keys=True)


def parse_usage(text: str) -> list[dict[str, Any]]:
    """Return every usage record found in ``text`` (usually an agent log)."""
    records = []
    for line in text.splitlines():
        if line.startswith(MARKER):
            try:
                value = json.loads(line[len(MARKER) :])
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                records.append(value)
    return records
