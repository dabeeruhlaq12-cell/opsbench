# OpsBench

[![CI](https://github.com/dabeeruhlaq12-cell/opsbench/actions/workflows/ci.yml/badge.svg)](https://github.com/dabeeruhlaq12-cell/opsbench/actions/workflows/ci.yml)
![Python 3.10–3.13](https://img.shields.io/badge/python-3.10%E2%80%933.13-blue)
![No runtime dependencies](https://img.shields.io/badge/runtime%20deps-none-brightgreen)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

**A benchmark of messy, real-world business-operations tasks for AI agents.**

OpsBench gives an agent a folder of the paperwork a small Indian event-rental and cooling-equipment
business actually runs on: scanned supplier invoices, a godown inward register typed from a book,
WhatsApp attendance exports in Hinglish, dispatch notes that get corrected an hour later, bank
statements with cryptic narrations, quotations in five different units. The agent has to produce the
answer an operations manager would: which invoices to hold, what each contractor is owed, which
trucks to send, who works which shift.

Every instance is generated, graded deterministically, and **proven solvable**: an independent
reference solver reads only the documents the agent sees and must score 100% on every instance
before it ships.

```
$ opsbench run --agent "{python} -m opsbench.agents.reference"
family                    n  mean score  pass rate  errors
----------------------------------------------------------
bank_reconciliation      10       1.000     100.0%       0
booking_decision         10       1.000     100.0%       0
...
overall                 100       1.000     100.0%       0
```

## Why another agent benchmark

Agent benchmarks have moved toward real work, but "business operations" in them usually means
customer-service tool calls or office software. The closest benchmarks to OpsBench are financial:
they test accounting from clean-ish records. Operations work in a small business is different in
three ways that matter for agents:

1. **The ground truth is spread across documents that disagree.** A labour contractor's dues come
   from a WhatsApp group where a supervisor corrects yesterday's headcount, a rate card with a
   Sunday premium, and an advances ledger where the payee's name is misspelt.
2. **Many answers are plans, not numbers.** Dispatch and rostering have many valid answers and one
   optimal cost. Grading them needs a feasibility checker and an exact optimum, not string matching.
3. **The formats are local.** ₹1,25,000 and 1.25 lakh and `Rs. 125000/-` are the same amount; GST
   is split into CGST and SGST or charged as IGST depending on where the buyer is; dates are DD/MM.

| | Domain | Inputs | Grading | Optimisation tasks | Hidden split |
|---|---|---|---|---|---|
| [τ-bench](https://github.com/sierra-research/tau-bench) | Retail and airline customer service | Tool APIs + simulated user | Final database state, pass^k | No | No |
| [TheAgentCompany](https://arxiv.org/abs/2412.14161) | Simulated software company | Web apps, code, chat | Checkpoints | No | No |
| [CRMArena](https://arxiv.org/abs/2411.02305) | CRM (Salesforce) | CRM org | Task-specific answer match | No | No |
| [FinMaster](https://arxiv.org/abs/2505.13533) | Accounting, audit, consulting | Synthetic text records | JSON answer match | No | No |
| [FinBalance](https://arxiv.org/abs/2606.15949) | Accounting reconciliation | Synthetic multi-document bundles | Ledger replay, exact | No | No |
| **OpsBench** | **SMB operations: AP, dues, stock, bank, GST, buying, dispatch, crew, scheduling, booking** | **Folder of messy documents** | **Field-level partial credit; feasibility + ratio to exact optimum** | **Yes (3 families)** | **Yes, with a published commitment** |

This table is our reading of each project's paper or README; see
[docs/related-work.md](docs/related-work.md) for details and what OpsBench borrows from each.
OpsBench does not replace any of them. It covers a slice of work they leave out.

## What is in v0.1

Ten task families, three difficulty levels each. The **public split** has 10 instances per family
(100 total); the **hidden split** has 20 per family (200 total) generated from a secret that is not in
this repository.

| Family | Category | What the agent must do |
|---|---|---|
| `three_way_match` | Accounts payable | Match supplier invoices against POs and goods receipts; approve or hold each, with reason codes (price above PO, short receipt, wrong GST, arithmetic, duplicate, no PO). |
| `vendor_dues` | Vendor payments | Work out each contractor's dues from Hinglish WhatsApp attendance, a rate card (half day, night shift, holiday premium), advances under misspelt names, no-show penalties and TDS. |
| `rental_inventory` | Inventory | Reconcile dispatch, return and site-to-site transfer challans against opening stock and a godown count: what is still out per event, expected stock, unexplained shortage. |
| `bank_reconciliation` | Accounting | Classify unpresented cheques, deposits in transit, bank-only entries, duplicate debits and book errors; compute both adjusted balances. |
| `gst_audit` | Tax compliance | Recompute CGST/SGST/IGST on outgoing invoices from a dated rate card and place-of-supply rules; flag wrong rate, wrong tax head, discount not applied. *(Simplified, invented rule set; not tax advice.)* |
| `procurement_quotes` | Procurement | Normalise quotes in pieces, dozens, bundles and kilograms, GST-inclusive or not, with MOQs, stock limits, lead times, expiry and shared per-trip freight; choose vendors jointly at minimum landed cost. |
| `dispatch_planning` | Logistics | Assign event loads to truck trips under weight, route and frame-space limits and fleet counts, at minimum cost. |
| `crew_rostering` | Workforce | Assign technicians to multi-day event shifts by skill, leave, rest and senior rules; maximise coverage, then minimise wages and allowances. |
| `project_schedule` | Project planning | Earliest completion, critical path and latest starts for a dome-tent installation with work-hour windows, lags, a holiday, late WhatsApp changes and a shared crane. |
| `booking_decision` | Operations decision | Check a client enquiry against stock, existing bookings, crew, distance and margin policy; accept, counter, decline or escalate, and quote. |

Per-family files, answer schemas and grading rules are in [docs/families.md](docs/families.md).

## How it works

```
                 seed ──▶ generator ──┬──▶ workspace/  (documents + TASK.md + task.json)  ──▶ agent ──▶ answer.json
                                      │                                                                     │
                                      └──▶ truth (never written to the workspace) ──────────▶ grader ◀──────┘
                                                                                                 │
     workspace files ──▶ reference solver ──▶ answer ──▶ grader  ==  1.0 for every instance (CI) │
                                                                                                 ▼
                                                                                    score, pass, named checks
```

* **Generators** (`src/opsbench/families/*.py`) build a small consistent world (a month of purchases,
  a dispatch day, a project) with a seeded RNG, then render it into documents with deliberate mess:
  mixed amount and date styles, corrections that override earlier messages, cancelled challans,
  rejected lots, misspelt names. Difficulty adds documents, traps and constraints.
* **Reference solvers** parse only the rendered documents. Requiring them to score 1.0 on every
  instance is the main guard against unsolvable tasks and wrong labels.
* **Graders** give partial credit through named checks, so a result tells you *what* the agent got
  wrong. Plan-type answers are checked for feasibility against every rule and scored as
  `optimal_cost / agent_cost`; an infeasible plan earns no objective credit.
* **The harness** writes each workspace to a fresh temporary directory, runs your agent command
  there with a scrubbed environment and a timeout, and reads `answer.json`.

## Quickstart

```bash
git clone https://github.com/dabeeruhlaq12-cell/opsbench && cd opsbench
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

opsbench list                                            # the ten families
opsbench show three_way_match-public-004 --out /tmp/ws   # look at one workspace
opsbench run --agent "{python} -m opsbench.agents.reference" --out results/reference
opsbench verify --manifest MANIFEST.public.sha256        # reproduce the public split bit for bit
pytest                                                   # full test suite
```

## Run it from Claude Code

OpsBench ships a [Claude Code plugin](plugins/opsbench/README.md) that installs the benchmark, estimates a run
before it spends anything, scores a Claude agent on the public split, and explains every failed check:

```
/plugin install opsbench --marketplace dabeeruhlaq12-cell/opsbench
/opsbench:setup
/opsbench:run api --model <model-id>       # or: /opsbench:run claude-code
/opsbench:explain
```

On Claude Code versions before 2.1.275, run `/plugin marketplace add dabeeruhlaq12-cell/opsbench` and then
`/plugin install opsbench@opsbench`. Your API key stays in your shell; see the
[plugin README](plugins/opsbench/README.md#give-it-an-api-key).

## Evaluating your agent

An agent is any command. For each instance the harness:

1. creates a temporary directory containing the documents, `TASK.md` (instructions and the exact
   answer schema) and `task.json` (instance id, family, difficulty);
2. runs your command with that directory as the working directory. Only `PATH`, `HOME`, locale and
   Python path variables are passed through; add others with `--pass-env NAME`;
3. reads `answer.json` from the directory when the command exits, grades it, and deletes the directory.

```bash
opsbench run --agent "python my_agent.py" --timeout 600 --out results/my-agent
pip install -e ".[claude]"
opsbench run --agent "{python} -m opsbench.agents.claude_api" \
    --pass-env ANTHROPIC_API_KEY --pass-env OPSBENCH_MODEL --family gst_audit --out results/claude
opsbench report results/claude                     # scores, token usage, every failed check
opsbench report results/claude --instance gst_audit-public-002 --workspace /tmp/ws
```

`{python}` expands to the interpreter running OpsBench. With `--out`, results go to `results.jsonl` (one graded
instance per line, with every check, written as each instance finishes) and `summary.json` (by family and
difficulty), plus each agent's raw `answer.json` under `answers/` and its stdout and stderr under `logs/`.
`opsbench plan` shows how many instances a selection covers and roughly how many input tokens they hold.

Two Claude agents come with the package. Both are deliberately simple starting points, not tuned baselines:

* [`opsbench.agents.claude_api`](src/opsbench/agents/claude_api.py) pastes every document into one Messages API
  call and asks for the JSON. Set `OPSBENCH_MODEL` to the model id.
* [`opsbench.agents.claude_code`](src/opsbench/agents/claude_code.py) runs a headless Claude Code session in
  the workspace with file tools only (no shell, web or MCP servers), so the model can read documents one at a
  time and revise.

Both print one `OPSBENCH_USAGE` line with the token counts the API reported, which `opsbench report` adds up.
`examples/claude_agent.py` still works and now calls `claude_api`.

## Results

| Agent | Mean score | Pass rate | Notes |
|---|---|---|---|
| `opsbench.agents.null` (empty answer) | 0.000 | 0% | Floor. Confirms empty answers earn nothing. |
| `opsbench.agents.reference` | 1.000 | 100% | Ceiling. Programmatic solver with the family's rules built in. |

No language-model results are reported yet. They will be added with the exact model, date,
prompt and harness version, alongside per-family breakdowns. Pull requests with reproducible
results are welcome.

## Reproducibility and the hidden split

* Generation uses only Python's `random.Random` seeded from fixed strings, so the public split is
  identical on every machine. `MANIFEST.public.sha256` holds a SHA-256 for every instance and one for
  the whole split; `opsbench verify --manifest MANIFEST.public.sha256` checks it, and CI runs it on
  Python 3.10 to 3.13.
* The hidden split is seeded from an HMAC of a maintainer secret. [docs/hidden-split.md](docs/hidden-split.md)
  publishes a SHA-256 commitment to that secret and the digest of the hidden instances, so anyone can
  later check that the hidden set was fixed before results were collected. Hidden results are scored
  by the maintainer on request.

## Limitations

Read these before quoting a number from OpsBench.

* **Synthetic data.** Every business, person and amount is invented. The documents imitate real
  formats, but they are generated from templates, so a model can learn the templates. The hidden
  split limits but does not remove this risk.
* **Documents in, answer out.** Agents read files and write one JSON answer. There are no live tools,
  APIs, databases or simulated colleagues to talk to, so this does not measure interactive tool use
  the way τ-bench or TheAgentCompany do.
* **The rules are ours.** Each family's policy file is a self-contained rule set written for the
  benchmark. The GST rules in particular are simplified and use invented rates. A model that applies
  real-world rules instead of the stated ones will lose points, by design.
* **Reference solvers share the rule logic of their generators in two families**
  (`procurement_quotes`, `booking_decision`). They still parse only the rendered documents, but a
  mistake in a shared rule would not be caught by the solver check there.
* **Isolation is a clean directory and a separate process, not a sandbox.** A malicious agent
  command can read the rest of your filesystem. Run untrusted agents inside a container with
  networking disabled.
* **100 public instances from 10 families**, not 100 hand-written tasks. Instances within a family
  share structure. Scores are averages over generated instances and should be read per family.
* **No human baseline yet.**

## Project layout

```
src/opsbench/
  core.py            Family base class, Instance, Grade and grading helpers
  fmt.py             Indian amount and date formats: render and parse
  names.py           Invented firm, person and place names
  splits.py          Seeding, public/hidden splits, manifests, secret commitment
  harness.py         Runs agent commands in temporary workspaces and grades them
  report.py          `opsbench plan` and `opsbench report`
  cli.py             `opsbench` command
  families/          One module per task family (generate, solve, grade)
  agents/            null and reference baselines; claude_api and claude_code agents
plugins/opsbench/    Claude Code plugin: skills and a standard-library launcher
.claude-plugin/      Marketplace manifest, so the repository installs as a plugin source
examples/            Example model adapter (kept for compatibility)
tests/               pytest suite (run in CI)
docs/                Families, related work, hidden split
```

## Contributing

New families are the most useful contribution. See [CONTRIBUTING.md](CONTRIBUTING.md) for the
checklist: deterministic generator, reference solver that passes every instance, partial-credit
grader, tests, and a regenerated manifest.

## Citation

If you use OpsBench, please cite it with the metadata in [CITATION.cff](CITATION.cff).

## License

MIT. See [LICENSE](LICENSE).
