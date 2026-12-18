# Task families

Each family is one module in `src/opsbench/families/`. Every instance's `TASK.md` states the exact
answer schema with an example, and every workspace has a policy or rules file that defines the
business rules the grader applies. To see a real instance:

```bash
opsbench show <family>-public-000 --out /tmp/ws && ls -R /tmp/ws
```

Difficulty 1, 2 and 3 cycle through the instances (index 0 is difficulty 1, index 1 is 2, and so on).
Higher difficulty adds documents, traps and constraints.

All money answers are graded to within ₹1. "Set" fields earn F1 partial credit and full credit only on
an exact match. Optimisation fields earn `optimal_cost / agent_cost` only if the plan is feasible.

---

## `three_way_match` (accounts payable)

**Workspace:** `purchase_orders.csv`, `goods_receipts.txt` (godown register: split receipts, lots
marked REJECTED), `invoices/scan_NN.txt` (scanned invoices in mixed amount and date formats,
different PO-reference styles), `ap_policy.md`.

**Traps:** rate above PO, billing more than was accepted at the godown, GST rate different from the PO,
arithmetic slips in a line or total, duplicates re-sent later with a reformatted invoice number,
invoices against a PO that doesn't exist.

**Answer:** `{"invoices": {file: {"status": "approve"|"hold", "issues": [code, ...]}}}`

**Grading:** per invoice, status (exact) and issue set (F1).

## `vendor_dues` (vendor payments)

**Workspace:** `attendance/<contractor>.txt` (WhatsApp group exports in Hinglish, with corrections,
no-shows, chatter and previous-month entries), `rate_card.md` (full-day rates, half day, night shift,
Sunday and holiday premium, transport per trip), `advances_ledger.csv` (cash and UPI advances, some
payee names misspelt, a previous-month settlement), `dues_policy.md` (no-show penalty, TDS above a
threshold).

**Answer:** `{"dues": {contractor: amount}, "total": amount}`

**Grading:** one money check per contractor and one for the total.

## `rental_inventory` (inventory)

**Workspace:** `opening_stock.csv` (with an alias column), `dispatch/DC-*.txt`, `returns/RC-*.txt`
(partial returns, damaged pieces, client-acknowledged losses, disputed shortages),
`transfers/ST-*.txt` (site-to-site, difficulty 2+), `physical_count.csv`, `stock_policy.md`.
Difficulty 3 adds a cancelled challan and an office copy of a challan that must not be counted twice.

**Answer:** `{"outstanding": {event: {item: qty}}, "expected_on_hand": {item: n}, "unexplained_shortage": {item: n}}`

**Grading:** the three fields are worth a third each; outstanding is exact per event, the others per item.

## `bank_reconciliation` (accounting)

**Workspace:** `cash_book.csv` (company's bank column, mixed amount formats, cheque numbers sometimes
missing leading zeros), `bank_statement.txt` (NEFT, CHQ, CLG, UPI, NACH and charge narrations with
transaction ids), `brs_policy.md`.

**Traps:** unpresented cheques, deposits in transit, charges, interest, a customer NEFT not yet booked,
a duplicated bank debit, a transposition error in the cash book (difficulty 2+).

**Answer:** lists of `unpresented_cheques`, `deposits_in_transit`, `bank_only_entries`,
`duplicate_bank_debits`, `book_errors` (`[{"ref", "correct_amount"}]`), and
`adjusted_book_balance` / `adjusted_bank_balance`.

**Grading:** F1 on each list (references are normalised, so `Chq No. 004512` and `4512` match), money
checks on corrected amounts and both balances. The generator asserts the two adjusted balances agree.

## `gst_audit` (tax compliance)

**Workspace:** `rate_card.csv` (rates by HSN/SAC code, some changing on an effective date),
`state_codes.csv` (with loose spellings), `gst_rules.md`, `invoices/inv_NN.txt`.

`gst_rules.md` is a **simplified rule set with invented rates written for this benchmark. It is not
tax advice and does not describe current Indian GST law.**

**Traps:** rate applied from the wrong side of an effective date, IGST charged on an intra-state
supply or the reverse, tax computed before the discount, arithmetic slips.

**Answer:** `{"invoices": {file: {"correct": bool, "cgst", "sgst", "igst", "issues": [code, ...]}}}`

**Grading:** per invoice, the correct flag, each tax head (money) and the issue set (F1).

## `procurement_quotes` (procurement)

**Workspace:** `requirement.md` (items, quantities, need-by date, ordering date, site), `quotes/quote_NN.txt`
from 3 to 6 vendors, `purchase_policy.md`.

**Traps:** prices per piece, dozen, bundle of 50 or kilogram with a stated weight per piece;
GST-inclusive and exclusive quotes; free delivery to site versus ex-works with per-trip freight;
minimum order quantities; partial stock; lead times; expired quotes. Freight is charged once per vendor
on the combined load, so the cheapest vendor per item is not always the cheapest plan. At difficulty 3
some items cannot be sourced in time by anyone, and the answer must say `"none"`.

**Answer:** `{"choices": {item: vendor | "none"}, "total_landed_cost": amount}`

**Grading:** each choice (exact, case and spacing ignored) and the total (money). Instances are kept
only if the best plan beats the next best by at least ₹5, so the optimum is unambiguous.

## `dispatch_planning` (logistics)

**Workspace:** `dispatch_whatsapp.txt` (jobs for the day, then later messages adding items, postponing
a job or sending a truck to the workshop), `item_weights.csv` (g, kg or t; per piece, set, coil or
100 sq ft), `fleet.csv` (own and hired trucks, trip cost by route band, dome-frame slots at
difficulty 3), `dispatch_rules.md`.

**Answer:** `{"trips": [{"truck_type", "events": [job, ...]}], "total_cost": amount}`

**Grading:** feasibility checks (each job exactly once, one route per trip, weight, frame space, fleet
counts), the stated total must equal the plan's own cost, and the objective is worth 4 checks at
`optimal / agent` cost. The optimum is computed exactly by enumerating groupings per route and
combining routes over truck usage.

## `crew_rostering` (workforce)

**Workspace:** `crew.csv` (skills, daily wage, home city, seniority), `demand.md` (per day and event,
required count per skill; out-of-city allowance table), `availability_whatsapp.txt` (leave notes in
Hinglish, one later taken back at difficulty 2+), `roster_rules.md` (one event per person per day,
skill held, maximum consecutive days at difficulty 2+, a senior on every crew at difficulty 3).

**Answer:** `{"assignments": [{"date", "event", "person", "skill"}], "unfilled": [{"date", "event", "skill", "count"}], "total_cost": amount}`

**Grading:** rule checks, coverage credit (filled / maximum fillable), consistency of `unfilled` and
`total_cost` with the plan, and an objective worth 4 checks. The optimum is lexicographic: maximise
filled slots, then minimise cost. It is computed exactly.

## `project_schedule` (project planning)

**Workspace:** `activities.md` (durations in hours, predecessors, curing and drying lags),
`calendar.md` (gate opening, work hours, crane hours, a holiday at difficulty 2+),
`site_whatsapp.txt` (a later duration change, an added dependency, a correction), `schedule_rules.md`.

Activities pause when their work window closes and resume at the next open hour; lags run on clock
time. At difficulty 3 one crane is shared by two activities, and the best order must be found.
Generation retries until the critical path is unique.

**Answer:** `{"earliest_completion": "YYYY-MM-DDTHH:MM", "critical_path": [ids], "latest_start": {id: "YYYY-MM-DDTHH:MM"}}`

**Grading:** completion (weight 2), critical path (weight 2; exact, else half credit by overlap),
each latest start (weight 1).

## `booking_decision` (operations decision)

**Workspace:** `enquiry.txt` (client WhatsApp chat), `inventory.csv`, `bookings.csv` (confirmed and
cancelled bookings; set-up and tear-down days block stock), `crew.csv`, `cost_sheet.md` (day rates,
costs, transport bands, distances), `policy.md` (minimum margin, maximum distance, advance, partner
sub-renting limits, escalation rules).

**Answer:** `{"decision": "accept"|"counter"|"decline"|"escalate", "reasons": [code, ...], "quote_total": amount | null, "sub_rent": {item: qty}}`

**Grading:** decision (weight 2), reasons (F1), quote (money, or must be null), sub-rent per item.
The policy is applied in a fixed order (escalate, then hard limits, then price), so each instance has
exactly one correct answer.
