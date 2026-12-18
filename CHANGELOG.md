# Changelog

## 0.2.0 (2026-12-18)

Claude Code plugin and reporting. The task instances are unchanged: the public-split manifest is the same
as in 0.1.0, so scores from both versions are comparable.

* Claude Code plugin in `plugins/opsbench`, installable from this repository as a marketplace:
  `/opsbench:setup`, `/opsbench:run` and `/opsbench:explain`, backed by a standard-library launcher that keeps
  OpsBench in its own virtual environment, shows a plan before any model run, and reads only the public split.
* `opsbench.agents.claude_api` (the former example adapter, now in the package) and
  `opsbench.agents.claude_code` (a headless Claude Code session with file tools only). Both print token usage.
  New `claude` extra installs the Anthropic SDK.
* `opsbench plan`: instances, difficulty mix and estimated input tokens for a selection.
* `opsbench report`: scores, token usage and cost from agent logs, every failed check with expected and actual
  values, the most frequent failures per family, and per-instance detail with the documents rebuilt.
* `opsbench run --out` now keeps each raw `answer.json` and writes `results.jsonl` as instances finish.
* CI validates the plugin and marketplace manifests and smoke-tests the launcher.

## 0.1.0 (2026-12-18)

First release.

* Ten task families: three-way match, vendor dues, rental inventory, bank reconciliation, GST audit,
  procurement quotes, dispatch planning, crew rostering, project schedule, booking decision.
* Public split of 100 instances with a SHA-256 manifest; hidden split of 200 instances with a
  published commitment.
* Agent-agnostic harness and `opsbench` CLI; null and reference baseline agents; example Claude adapter.
