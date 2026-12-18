"""The floor: an agent that answers nothing."""

from __future__ import annotations

import json
from pathlib import Path

from opsbench.core import ANSWER_FILE


def main() -> None:
    Path(ANSWER_FILE).write_text(json.dumps({}) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
