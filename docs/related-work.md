# Related work

This is how we understand the closest existing benchmarks, from their papers and READMEs as of
December 2026. Corrections are welcome.

**[τ-bench](https://arxiv.org/abs/2406.12045)** ([code](https://github.com/sierra-research/tau-bench))
evaluates agents that talk to a simulated user and call domain APIs (retail, airline) while following
a policy document. Success is judged on the final database state, and its pass^k metric measures
consistency across repeated trials. *What OpsBench borrows:* a written policy that the agent must
follow rather than its own idea of the rules. *What differs:* OpsBench has no conversation; the
difficulty is in reading and reconciling documents.

**[TheAgentCompany](https://arxiv.org/abs/2412.14161)** builds a simulated software company with web
apps, code repositories and simulated colleagues, and grades long-horizon tasks with checkpoints.
*Borrowed:* partial credit through named checkpoints. *Differs:* OpsBench is far lighter to run (no
services, no network) and targets operations rather than software and office work.

**[CRMArena](https://arxiv.org/abs/2411.02305)** and CRMArena-Pro evaluate agents on tasks inside a
Salesforce CRM organisation. *Differs:* OpsBench's data is unstructured paperwork rather than a
well-formed CRM schema.

**[FinMaster](https://arxiv.org/abs/2505.13533)** generates synthetic financial records with a
simulator and tests literacy, accounting, auditing (finding injected errors) and consulting tasks,
183 tasks in all. **[FinBalance](https://arxiv.org/abs/2606.15949)** generates multi-document
accounting bundles deterministically, asks for journal entries and a balance sheet, replays the
entries through a ledger to grade them, and includes forced-contradiction records. Its paper states
that it has no hidden split.

*Borrowed from both:* deterministic synthetic generation with labels computed by construction, and
injected errors as the thing to find. *What OpsBench adds:*

* **Operations, not only accounting:** physical stock moving out and back, trucks, crews, schedules,
  and booking decisions, next to the accounts-payable and bank work that touches them.
* **Plan-type answers** graded by a feasibility checker plus the ratio to an exactly computed optimum.
* **A reference solver per family that parses only the rendered documents**, run on every instance
  in CI, as evidence that each instance is solvable and correctly labelled.
* **A hidden split with a published commitment**, so results on it can be trusted not to be tuned to
  the test set.
* **Indian small-business conventions:** lakh notation, CGST/SGST/IGST, DD/MM dates, Hinglish notes,
  challans and godown registers.

OpsBench is narrower than all of these in one important way: there are no tools or live systems to
operate. See the Limitations section of the README.
