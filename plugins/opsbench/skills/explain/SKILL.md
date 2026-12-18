---
description: Explain why an agent lost points on OpsBench, using the results folder from an OpsBench run. Use when the user asks about OpsBench failures, scores or a specific OpsBench instance.
argument-hint: "[results-folder] [instance-id]"
allowed-tools:
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/opsbench_plugin.py" report *)
  - Read
  - Grep
  - Glob
---

# Explain OpsBench failures

Arguments: `$ARGUMENTS` (an optional results folder and an optional instance id such as `gst_audit-public-002`).

Launcher, with `--data-dir` exactly as written:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/opsbench_plugin.py" report --data-dir "${CLAUDE_PLUGIN_DATA}" [RESULTS_FOLDER] [--instance ID --workspace DIR]
```

With no folder it reads the latest run under `./opsbench-results/`.

## Steps

1. Run `report` for the folder. It lists the scores, every instance below 1.0 with the checks it failed
   (most show the expected and the actual value), and the most frequent failures per family.
2. Pick the instances to explain: the one the user named, otherwise up to three that show the most common
   failure patterns, preferring different families.
3. For each, run `report --instance ID --workspace DIR`, with DIR a new folder under the system temp
   directory. Then read:
   - the agent's saved answer (the path the report prints),
   - `TASK.md` and the policy or rules file in DIR,
   - the documents that decide each failed check. Find the line that settles the expected value.
   - the agent log, if the instance has an error (for example, no JSON in the reply, or a timeout).
4. Name the cause of each failure in one line, with evidence. Typical causes: a later message corrects an
   earlier one and the agent used the old value; a rule in the policy file was skipped or applied wrongly;
   an amount in lakh or `Rs. .../-` format was misread; arithmetic; a name not copied exactly as the task
   requires; an item left out; a plan that breaks a constraint; a reply cut off before the JSON ended.

## How to answer

- Start with the pattern that cost the most points, then the others, each with an instance id, the check
  name, expected vs actual, and the document line that decides it.
- Only claim a cause you saw in the files. If the documents don't settle it, say so.
- If the fix is on the agent's side (prompt, more output tokens, a tool loop), suggest it. Don't suggest
  changing OpsBench's documents, rules or graders.
- Public split only. Never look for or use a hidden-split secret.
