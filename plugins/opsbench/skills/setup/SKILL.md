---
description: Install OpsBench for the OpsBench plugin and check the setup (Python environment, API key, claude command).
argument-hint: "[--force] [--source URL-or-folder]"
disable-model-invocation: true
allowed-tools:
  - Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/opsbench_plugin.py" doctor *)
---

# Set up OpsBench

Arguments: `$ARGUMENTS`

Launcher, with `--data-dir` exactly as written:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/opsbench_plugin.py" <doctor|setup> --data-dir "${CLAUDE_PLUGIN_DATA}" [options]
```

1. Run `doctor` and show the user what is present and missing.
2. If OpsBench is missing or too old, or the user passed `--force`, tell the user in one line that setup
   creates a Python virtual environment in the plugin's data folder and installs the pinned OpsBench release
   and the Anthropic Python SDK from the internet. Then run `setup` with the user's arguments. The Bash
   permission prompt is where they approve it.
3. Run `doctor` again and confirm the result.
4. If no API key is found, explain the two options, without asking for the key itself:
   - `OPSBENCH_ANTHROPIC_API_KEY`: used only for OpsBench runs. Set it in the shell before starting Claude
     Code. This is the better choice when Claude Code itself is signed in with a Claude subscription,
     because exporting `ANTHROPIC_API_KEY` there would change how Claude Code bills its own usage.
   - `ANTHROPIC_API_KEY`: also works.
   The `claude-code` agent needs no key; it uses the `claude` login.
5. Point the user to `/opsbench:run` next. Suggest a free check first: `/opsbench:run reference --per-family 1`.

Never ask the user to paste a key into the chat, and never print or store one.
