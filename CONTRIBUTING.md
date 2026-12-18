# Contributing

Thanks for helping. The most useful contributions are new task families, bug reports about wrong
labels, and reproducible results for real agents.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
make install
make lint test verify
```

## Adding a task family

1. Create `src/opsbench/families/<id>.py` with a `Family` subclass (see `three_way_match.py`):
   * `generate(rng, difficulty)` returns `(prompt, files, truth)`. Use only `rng`. Sort anything that
     comes from a set or dict before rendering. Invent every name and number (`opsbench.names`).
     Put the business rules in a `.md` file in the workspace, and the exact answer schema with an
     example in the prompt.
   * `solve(files)` parses **only the rendered files** and computes the answer. Keep it independent of
     the generator's internals where you can; that is what makes it a real check.
   * `grade(answer, truth)` is decorated with `@safe_grade` and returns named checks with partial credit.
     For plan-type answers, check feasibility against every rule and score `optimal_cost / agent_cost`.
2. Register it in `src/opsbench/registry.py`.
3. Run `make test verify`. The suite checks that the reference solver passes every public instance,
   that empty and malformed answers don't crash or score, that generation is deterministic, and that
   perturbed answers earn partial credit.
4. Adding a family changes the public split: run `make manifest`, bump the version in `pyproject.toml`
   and `src/opsbench/__init__.py`, and note it in `CHANGELOG.md`.

## Reporting a wrong label

Open an issue with the instance id (for example `gst_audit-public-007`), the field, what you think
the answer is and why, quoting the relevant document lines.

## Submitting results

Include the exact agent command or code, model id and date, `summary.json`, and the OpsBench version.

## Commit style

Small commits with imperative subjects (`Add crew rostering family`, `Fix GRN parsing for split lots`).
Run `make lint test` before pushing; CI runs the same checks.
