"""The ceiling: run the family's reference solver on the workspace in the current directory.

The solver only sees the files an agent would see, so a perfect score here shows
that every instance can be solved from its documents alone.
"""

from __future__ import annotations

import json
from pathlib import Path

from opsbench.core import ANSWER_FILE, META_FILE, TASK_FILE
from opsbench.harness import read_workspace
from opsbench.registry import get_family


def main() -> None:
    workdir = Path.cwd()
    files = read_workspace(workdir)
    meta = json.loads(files.pop(META_FILE))
    files.pop(TASK_FILE, None)
    files.pop(ANSWER_FILE, None)
    answer = get_family(meta["family"]).solve(files)
    (workdir / ANSWER_FILE).write_text(json.dumps(answer, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
