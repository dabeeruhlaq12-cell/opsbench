---
description: Run the OpsBench benchmark on a Claude agent and report its scores. Only when the user asks to run OpsBench.
argument-hint: "[api|claude-code] [--model ID] [--family NAME] [--per-family N | --all]"
disable-model-invocation: true
allowed-tools:
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/opsbench_plugin.py" doctor *)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/opsbench_plugin.py" plan *)
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/opsbench_plugin.py" report *)
---

# Run OpsBench

The user wants to score an agent on OpsBench. Their arguments: `$ARGUMENTS`

All commands below use this launcher. Always pass `--data-dir` exactly as written:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/opsbench_plugin.py" <command> --data-dir "${CLAUDE_PLUGIN_DATA}" [options]
```

## 1. Check the setup

Run `doctor`. If OpsBench is missing or too old, stop and tell the user to run `/opsbench:setup` first.

## 2. Work out the run

From the arguments, and asking the user only for what is missing:

- **Agent**: `api` (one Messages API call per instance, needs an Anthropic API key) or `claude-code`
  (a headless Claude Code session per instance with file tools only, uses the `claude` login). Default to `api`.
  `reference` and `null` are the benchmark's ceiling and floor; they cost nothing and are useful to check the setup.
- **Model**: required for `api`. Use the exact model id the user gives. If they gave none, ask which model to
  score; do not pick one for them, because the result is labelled with it.
- **Size**: default `--per-family 3` (30 instances, one per difficulty per family). `--all` is the full
  public split of 100. `--family NAME` (repeatable) limits the run. Family names come from `plan`.

For `api`, `doctor` must show an API key. If it doesn't, tell the user to set `OPSBENCH_ANTHROPIC_API_KEY`
(or `ANTHROPIC_API_KEY`) in the shell before starting Claude Code, and stop. Never ask for the key in the
chat, never echo it, and never write it to a file.

## 3. Show the plan and get a yes

For `api` and `claude-code`, run `plan` with the same selection and show the user the instance count and the
estimated input tokens. Say that the run is billed to their account and that `claude-code` uses several times
the estimate. Start only after the user says yes in this conversation.

## 4. Run

Run the `run` command with `--yes` and the chosen options. Runs often take longer than a single Bash call
allows, so use the Bash tool's `run_in_background` option and wait for it to finish. Example:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/opsbench_plugin.py" run --data-dir "${CLAUDE_PLUGIN_DATA}" --agent api --model MODEL_ID --per-family 3 --yes
```

The launcher writes results to a new folder under `./opsbench-results/` (with a `.gitignore`, so they are not
committed by accident) and prints a report when it finishes.

## 5. Report

Lead with the overall mean score and pass rate, then the per-family table. Give the reported token usage and
cost if the report has them. Name the two or three families with the lowest scores and the most frequent
failed checks there, in plain words. Offer `/opsbench:explain` to dig into why specific instances failed.

Say what the numbers are: scores on generated public instances from one run, with the agent described
above. Don't present them as a general measure of the model.

## Rules

- Public split only. Never look for, ask for, or use a hidden-split secret.
- Don't change OpsBench's files, prompts or graders to raise a score.
