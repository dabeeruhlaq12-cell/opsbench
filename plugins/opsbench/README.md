# OpsBench plugin for Claude Code

Score a Claude agent on [OpsBench](../../README.md) without leaving Claude Code. The plugin installs the
benchmark in its own Python environment, shows what a run will cost before it starts, runs the agent on the
public split, and explains every failed check.

```
/opsbench:setup                                   install OpsBench and check the API key
/opsbench:run api --model <model-id>              score a model, 30 instances by default
/opsbench:run claude-code                         score Claude Code itself as the agent
/opsbench:explain                                 why did the last run lose points?
```

## Install

In Claude Code 2.1.275 or later:

```
/plugin install opsbench --marketplace dabeeruhlaq12-cell/opsbench
```

On older versions, add the marketplace first:

```
/plugin marketplace add dabeeruhlaq12-cell/opsbench
/plugin install opsbench@opsbench
```

Then run `/opsbench:setup`. It creates a virtual environment in the plugin's data folder
(`~/.claude/plugins/data/opsbench-opsbench/`) and installs the matching OpsBench release and the Anthropic
Python SDK into it. Nothing is installed into your own Python. You need Python 3.10 or later on `PATH`.

## Give it an API key

The `api` agent calls the Messages API with your key. Set it in the shell **before** you start Claude Code;
never paste it into the chat.

```bash
export OPSBENCH_ANTHROPIC_API_KEY=...   # used only for OpsBench runs
claude
```

`OPSBENCH_ANTHROPIC_API_KEY` is passed to the agent processes as `ANTHROPIC_API_KEY` and nowhere else. Use it
when Claude Code itself is signed in with a Claude subscription: exporting `ANTHROPIC_API_KEY` in that shell
would make Claude Code bill its own usage to the key as well. If `ANTHROPIC_API_KEY` is already set, the plugin
uses it.

The `claude-code` agent needs no key: it runs the `claude` command you already have, with its login.

## What a run does

| Step | Command | Notes |
|---|---|---|
| Check | `doctor` | Python, OpsBench version, Anthropic SDK, which key variable is set (never its value), `claude` on `PATH`. |
| Estimate | `plan` | Instances per family and difficulty, and estimated input tokens (about 4 characters per token). |
| Confirm | | A run that calls a model stops after the plan unless it is repeated with `--yes`. `/opsbench:run` asks you first. |
| Run | `run` | Public split only. Results go to `./opsbench-results/<time>-<agent>-<model>/`, with a `.gitignore` so they are not committed by accident. |
| Report | `report` | Scores by family, tokens and cost from the agents' usage lines, and every failed check with expected and actual values. |

### Agents

| `--agent` | What runs in each workspace | Cost |
|---|---|---|
| `api` | `opsbench.agents.claude_api`: all documents in one Messages API call, JSON reply. Needs `--model`. | Billed to your API key. |
| `claude-code` | `opsbench.agents.claude_code`: a headless `claude -p` session with only `Read`, `Write`, `Edit`, `Glob` and `Grep` (no shell, no web, no MCP servers). `--model` optional; `--max-budget-usd` caps each instance. | Billed to the `claude` login (subscription or key). Several times the token estimate. |
| `reference` | The benchmark's reference solver. | Free. Use it to check the setup. |
| `null` | An empty answer. | Free. |

### Sizes

`--per-family 3` (default) runs one instance of each difficulty in each of the ten families, 30 in all.
`--all` runs the full public split of 100. `--family NAME` (repeatable) narrows the run.

### Results folder

```
opsbench-results/20261218-211846-api-<model>/
  run.json        agent, model, OpsBench and plugin versions, options, start and end time (no secrets)
  summary.json    scores by family and difficulty
  results.jsonl   one graded instance per line, with every check (written as each instance finishes)
  answers/        the raw answer.json each instance produced
  logs/           each agent's stdout and stderr, including its token usage line
```

`/opsbench:explain` reads this folder, rebuilds the documents of the worst instances, and traces each failed
check back to the line in the documents that decides it.

## Use the launcher without Claude Code

The skills call one standard-library script. You can run it directly:

```bash
L=plugins/opsbench/scripts/opsbench_plugin.py
python3 $L setup --source .                      # from a checkout instead of the pinned release
python3 $L plan --per-family 3
python3 $L run --agent api --model <model-id> --yes
python3 $L report                                # latest run; or pass a folder
python3 $L report --instance gst_audit-public-002 --workspace /tmp/ws
```

Outside Claude Code the virtual environment goes to `~/.cache/opsbench-plugin` unless you pass `--data-dir`.
`--python` (or `$OPSBENCH_PYTHON`) points the launcher at an environment that already has OpsBench 0.2 or
later.

## Limits

* **Public split only.** The hidden split needs the maintainer's secret, which the plugin never reads.
  Hidden-split scores are produced by the maintainer on request.
* **Not a sandbox.** Agents run as local processes in temporary folders. The `claude-code` agent can read
  files outside its workspace with its `Read` tool. Run untrusted agents in a container.
* **Runs are sequential.** A 30-instance `api` run makes 30 model calls one after another; a `claude-code`
  run starts 30 Claude Code sessions one after another and takes much longer.
* **The token estimate is a rough guide.** Actual usage is in the report, taken from what the API returned.
* **Tested without a live model.** The test suite and CI drive both Claude agents with stand-ins for the
  Anthropic SDK and the `claude` command, plus the reference agent end to end. The first real API run is the
  first live check; please open an issue if anything in the wiring breaks.
