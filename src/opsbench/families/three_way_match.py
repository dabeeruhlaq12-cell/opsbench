"""Three-way match: purchase orders vs goods receipts vs vendor invoices.

Accounts payable at an event-rental company: before paying a supplier, every
invoice is matched against the purchase order (agreed rate, GST rate) and the
goods receipt notes written at the godown (what actually arrived). The agent
must decide, per invoice, whether to approve it or hold it, and why.
"""

from __future__ import annotations

import csv
import io
import random
import re
from typing import Any

from opsbench.core import Check, Family, Grade, GradeError, as_dict, safe_grade, set_check
from opsbench.fmt import parse_date, parse_inr, r2, render_date, render_inr
from opsbench.names import firm, gstin, unique

BUYER = "Meridian Event Services Pvt. Ltd."

# code, description variants, unit, base rate, gst %
CATALOG = (
    ("FC-01", ("Folding chair (steel)", "Folding Chair steel", "Steel folding chair"), "pcs", 450, 18),
    ("RT-05", ("Round table 5ft", "Round Table 5 ft", "5ft round table"), "pcs", 2100, 18),
    ("TR-2M", ("Aluminium truss 2m", "Alu truss 2 mtr", "Truss aluminium 2m"), "pcs", 6800, 18),
    ("SC-SF", ("Shamiana cloth", "Shamiana cloth (sq ft)", "Shamiyana kapda"), "sqft", 38, 5),
    ("LP-04", ("LED par light 54x3W", "LED Par 54*3", "Par light LED"), "pcs", 3200, 18),
    ("AC-75", ("Air cooler 75L", "Desert cooler 75 ltr", "Cooler 75L"), "pcs", 7400, 18),
    ("CB-4M", ("Copper cable 4 sq mm", "4 sqmm cable (per m)", "Cable 4sq.mm"), "m", 58, 18),
    ("FE-06", ("Fire extinguisher 6kg ABC", "Fire Ext. 6 kg", "ABC extinguisher 6kg"), "pcs", 2650, 18),
    ("CP-SF", ("Carpet (sq ft)", "Carpet per sqft", "Floor carpet sqft"), "sqft", 22, 12),
    ("NB-12", ("Nut-bolt set M12", "M12 nut bolt set", "Nut bolt M12"), "set", 34, 18),
)

SUPPLIER_TRADES = ("Traders", "Enterprises", "Suppliers", "Hardware", "Fabricators", "Electricals", "Agencies")

ISSUES = ("price_above_po", "qty_exceeds_receipt", "gst_rate_mismatch", "arithmetic_error", "duplicate_invoice", "no_po")


class ThreeWayMatch(Family):
    id = "three_way_match"
    title = "Three-way match of supplier invoices"
    category = "accounts payable"
    summary = "Match vendor invoices against purchase orders and goods receipts; approve or hold each one with reasons."

    # ------------------------------------------------------------------ generate
    def generate(self, rng: random.Random, difficulty: int) -> tuple[str, dict[str, str], dict[str, Any]]:
        import datetime as dt

        n_invoices = {1: 4, 2: 7, 3: 10}[difficulty]
        n_dupes = {1: 0, 2: 1, 3: 2}[difficulty]
        n_originals = n_invoices - n_dupes
        vendors = unique(rng, firm, n_originals, trade=None)
        vendors = [" ".join(v.split()[:2] + [rng.choice(SUPPLIER_TRADES)]) for v in vendors]
        start = dt.date(2027, 1, 4) + dt.timedelta(days=rng.randrange(60))

        po_rows: list[dict[str, Any]] = []
        grn_lines: list[tuple[dt.date, int, tuple[Any, ...]]] = []
        invoices: list[dict[str, Any]] = []
        po_numbers = rng.sample(range(2000, 2999), n_originals + 1)
        grn_no = rng.randrange(300, 600)

        # Decide which issues to inject into which original invoices.
        issue_pool = ["price_above_po", "qty_exceeds_receipt", "gst_rate_mismatch", "arithmetic_error", "no_po"]
        n_bad = {1: 2, 2: 4, 3: 6}[difficulty]
        bad_slots = rng.sample(range(n_originals), min(n_bad, n_originals))
        injected: dict[int, list[str]] = {}
        for slot in bad_slots:
            k = 2 if (difficulty == 3 and rng.random() < 0.4) else 1
            injected[slot] = rng.sample(issue_pool, k)
            if "no_po" in injected[slot]:
                injected[slot] = ["no_po"]  # an invoice with no PO cannot be matched further

        for i in range(n_originals):
            po_no = po_numbers[i]
            vendor = vendors[i]
            issues = injected.get(i, [])
            items = rng.sample(CATALOG, rng.randint(1, 3 if difficulty > 1 else 2))
            po_date = start + dt.timedelta(days=rng.randrange(0, 10))
            receipt_date = po_date + dt.timedelta(days=rng.randrange(2, 8))
            inv_date = receipt_date + dt.timedelta(days=rng.randrange(0, 4))
            lines = []
            line_bad_price = rng.randrange(len(items)) if "price_above_po" in issues else -1
            line_bad_qty = rng.randrange(len(items)) if "qty_exceeds_receipt" in issues else -1
            for j, (code, names, unit, base_rate, gst_pct) in enumerate(items):
                rate = float(round(base_rate * rng.uniform(0.85, 1.15), 0 if base_rate > 100 else 1))
                qty = (
                    rng.choice([20, 40, 50, 60, 80, 100, 120, 150, 200, 250])
                    if unit == "pcs" or unit == "set"
                    else rng.choice([500, 800, 1200, 1500, 2400, 3000])
                )
                if unit == "pcs" and base_rate > 3000:
                    qty = rng.choice([4, 6, 8, 10, 12, 16, 20])
                if "no_po" not in issues:
                    po_rows.append(
                        {
                            "po_no": po_no,
                            "po_date": po_date,
                            "vendor": vendor,
                            "code": code,
                            "description": names[0],
                            "unit": unit,
                            "rate": rate,
                            "qty": qty,
                            "gst_pct": gst_pct,
                        }
                    )
                # Receipts: sometimes short-shipped, sometimes split across GRNs, sometimes with a rejected lot.
                received = qty if rng.random() < 0.6 else qty - rng.choice([2, 4, 5, 10]) if qty > 12 else qty
                billed_qty = received
                if j == line_bad_qty:
                    billed_qty = received + rng.choice([2, 5, 10, 20]) if received > 12 else received + 1
                if "no_po" not in issues or rng.random() < 0.5:
                    parts = [received] if (received < 10 or rng.random() < 0.6) else [received // 2, received - received // 2]
                    for part in parts:
                        grn_lines.append((receipt_date, len(grn_lines), (po_no, code, names, part, True)))
                    if difficulty >= 2 and rng.random() < 0.3:
                        grn_lines.append((receipt_date, len(grn_lines), (po_no, code, names, rng.choice([2, 3, 5]), False)))
                bill_rate = rate
                if j == line_bad_price:
                    bill_rate = float(round(rate * rng.choice([1.04, 1.06, 1.1, 1.12]), 0 if rate > 100 else 1))
                lines.append({"code": code, "desc": rng.choice(names), "unit": unit, "qty": billed_qty, "rate": bill_rate})
            gst_on_po = items[0][4]
            billed_gst = gst_on_po
            if "gst_rate_mismatch" in issues:
                billed_gst = rng.choice([p for p in (5, 12, 18, 28) if p != gst_on_po])
            # All lines of one invoice must share a GST rate; keep PO consistent with that.
            for row in po_rows:
                if row["po_no"] == po_no:
                    row["gst_pct"] = gst_on_po
            invoices.append(
                {
                    "vendor": vendor,
                    "vendor_gstin": gstin(rng, rng.choice(["23", "23", "08", "27"])),
                    "inv_no": f"{''.join(w[0] for w in vendor.split()[:2]).upper()}/26-27/{rng.randrange(40, 900):04d}",
                    "inv_date": inv_date,
                    "received": inv_date + dt.timedelta(days=rng.randrange(1, 4)),
                    "po_no": po_no if "no_po" not in issues else po_numbers[-1],
                    "lines": lines,
                    "gst_pct": billed_gst,
                    "arith_error": "arithmetic_error" in issues,
                    "issues": sorted(issues),
                }
            )

        # Duplicates: a re-sent copy of an earlier invoice, received later, number formatted differently.
        for src in rng.sample(invoices[:n_originals], n_dupes):
            dup = dict(src)
            dup["inv_no"] = self._reformat_invoice_no(rng, src["inv_no"])
            dup["received"] = src["received"] + dt.timedelta(days=rng.randrange(3, 15))
            dup["issues"] = ["duplicate_invoice"]
            dup["is_duplicate"] = True
            invoices.append(dup)

        rng.shuffle(invoices)
        files: dict[str, str] = {}
        truth: dict[str, Any] = {"invoices": {}}
        used_names: set[str] = set()
        for k, inv in enumerate(invoices):
            name = f"invoices/scan_{k + 1:02d}.txt"
            used_names.add(name)
            files[name] = self._render_invoice(rng, inv)
            truth["invoices"][name] = {
                "status": "hold" if inv["issues"] else "approve",
                "issues": inv["issues"],
            }

        files["purchase_orders.csv"] = self._render_pos(po_rows)
        grn_lines.sort(key=lambda t: (t[0], t[1]))
        register = []
        for offset, (date, _, (po_no, code, names, qty, accepted)) in enumerate(grn_lines):
            register.append(self._grn_line(rng, grn_no + offset, date, po_no, code, names, qty, accepted))
        files["goods_receipts.txt"] = "GODOWN INWARD REGISTER (typed from the register book)\n\n" + "\n".join(register) + "\n"
        files["ap_policy.md"] = POLICY
        prompt = PROMPT.format(n=len(invoices))
        return prompt, files, truth

    @staticmethod
    def _grn_line(rng: random.Random, grn_no: int, date, po_no: int, code: str, names, qty: int, accepted: bool) -> str:  # type: ignore[no-untyped-def]
        d = render_date(date, rng)
        desc = rng.choice(names)
        po_ref = rng.choice([f"PO {po_no}", f"P.O.{po_no}", f"PO#{po_no}", f"P.O. No. {po_no}"])
        if not accepted:
            return f"{d} | GRN-{grn_no} | {po_ref} | {code} {desc} qty {qty} REJECTED (damaged in transit, sent back)"
        template = rng.choice(
            [
                "{d} | GRN-{g} | {po} | {code} {desc} x {q} recd ok",
                "GRN {g} dt {d}: {po}, {code} ({desc}) qty {q} received",
                "{d} | GRN-{g} | {po} | {code} {desc} qty {q} (checked by store, ok)",
            ]
        )
        return template.format(d=d, g=grn_no, po=po_ref, code=code, desc=desc, q=qty)

    @staticmethod
    def _reformat_invoice_no(rng: random.Random, inv_no: str) -> str:
        options = [inv_no.replace("/", "-"), inv_no.lower(), inv_no.replace("/", " / "), inv_no.replace("/26-27/", "/2026-27/")]
        options = [o for o in options if re.sub(r"[^A-Za-z0-9]", "", o).upper() == re.sub(r"[^A-Za-z0-9]", "", inv_no).upper()]
        return rng.choice(options)

    @staticmethod
    def _render_pos(rows: list[dict[str, Any]]) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(["po_no", "po_date", "vendor", "item_code", "description", "unit", "rate_inr", "qty_ordered", "gst_pct"])
        for r in sorted(rows, key=lambda r: (r["po_no"], r["code"])):
            writer.writerow(
                [
                    r["po_no"],
                    r["po_date"].isoformat(),
                    r["vendor"],
                    r["code"],
                    r["description"],
                    r["unit"],
                    f"{r['rate']:g}",
                    r["qty"],
                    r["gst_pct"],
                ]
            )
        return buf.getvalue()

    def _render_invoice(self, rng: random.Random, inv: dict[str, Any]) -> str:
        subtotal = r2(sum(r2(line["qty"] * line["rate"]) for line in inv["lines"]))
        gst = r2(subtotal * inv["gst_pct"] / 100)
        total = r2(subtotal + gst)
        line_amounts = [r2(line["qty"] * line["rate"]) for line in inv["lines"]]
        if inv["arith_error"]:
            if rng.random() < 0.5 or len(line_amounts) == 1:
                total = r2(total + rng.choice([100, 900, 1000, -1000, 450]))
            else:
                j = rng.randrange(len(line_amounts))
                line_amounts[j] = r2(line_amounts[j] + rng.choice([500, 1000, 2000]))
                subtotal = r2(sum(line_amounts))
                gst = r2(subtotal * inv["gst_pct"] / 100)
                total = r2(subtotal + gst)
        po_ref = rng.choice([f"PO No: {inv['po_no']}", f"Against your order no. {inv['po_no']}", f"P.O. #{inv['po_no']}"])
        out = [
            "TAX INVOICE",
            inv["vendor"],
            f"GSTIN: {inv['vendor_gstin']}",
            f"Invoice No: {inv['inv_no']}        Date: {render_date(inv['inv_date'], rng)}",
            f"Bill To: {BUYER}",
            po_ref,
            "-" * 64,
            f"{'Sr':<3} {'Item':<34}  {'Qty':>6}  {'Rate':>12}  {'Amount':>14}",
        ]
        for k, (line, amount) in enumerate(zip(inv["lines"], line_amounts, strict=True), 1):
            item = f"{line['code']} {line['desc']}"
            out.append(f"{k:<3} {item:<34}  {line['qty']:>6}  {render_inr(line['rate'], rng):>12}  {render_inr(amount, rng):>14}")
        out += [
            "-" * 64,
            f"Sub Total: {render_inr(subtotal, rng)}",
            f"GST @ {inv['gst_pct']}%: {render_inr(gst, rng)}",
            f"Grand Total: {render_inr(total, rng)}",
            "",
            f"[stamp] Received at office: {render_date(inv['received'], rng)}",
        ]
        return "\n".join(out) + "\n"

    # ------------------------------------------------------------------ solve
    def solve(self, files: dict[str, str]) -> dict[str, Any]:
        pos: dict[tuple[int, str], dict[str, Any]] = {}
        for row in csv.DictReader(io.StringIO(files["purchase_orders.csv"])):
            pos[(int(row["po_no"]), row["item_code"])] = {"rate": float(row["rate_inr"]), "gst": int(row["gst_pct"])}
        po_numbers = {k[0] for k in pos}

        received: dict[tuple[int, str], int] = {}
        for line in files["goods_receipts.txt"].splitlines():
            m_po = re.search(r"P\.?O\.?\s*(?:No\.\s*)?#?\s*(\d{4})", line)
            m_code = re.search(r"\b([A-Z]{2}-[0-9A-Z]{2})\b", line)
            m_qty = re.search(r"(?:\bx|\bqty)\s+(\d+)", line)
            if not (m_po and m_code and m_qty) or "REJECTED" in line:
                continue
            key = (int(m_po[1]), m_code[1])
            received[key] = received.get(key, 0) + int(m_qty[1])

        parsed = []
        for name in sorted(f for f in files if f.startswith("invoices/")):
            parsed.append((name, _parse_invoice(files[name])))

        seen: dict[tuple[str, str], tuple[Any, str]] = {}
        dupes: set[str] = set()
        for name, inv in sorted(parsed, key=lambda p: (p[1]["received"], p[0])):
            key = (inv["vendor"], re.sub(r"[^A-Za-z0-9]", "", inv["inv_no"]).upper().replace("202627", "2627"))
            if key in seen:
                dupes.add(name)
            else:
                seen[key] = (inv["received"], name)

        result: dict[str, Any] = {}
        for name, inv in parsed:
            issues: set[str] = set()
            if name in dupes:
                issues.add("duplicate_invoice")
            elif inv["po_no"] not in po_numbers:
                issues.add("no_po")
            else:
                sub = 0.0
                for line in inv["lines"]:
                    po = pos.get((inv["po_no"], line["code"]))
                    if po is None:
                        issues.add("no_po")
                        continue
                    if line["rate"] > po["rate"] + 1e-9:
                        issues.add("price_above_po")
                    if line["qty"] > received.get((inv["po_no"], line["code"]), 0):
                        issues.add("qty_exceeds_receipt")
                    if inv["gst_pct"] != po["gst"]:
                        issues.add("gst_rate_mismatch")
                    if abs(r2(line["qty"] * line["rate"]) - line["amount"]) > 0.01:
                        issues.add("arithmetic_error")
                    sub += line["amount"]
                gst = r2(inv["subtotal"] * inv["gst_pct"] / 100)
                if (
                    abs(r2(sub) - inv["subtotal"]) > 0.01
                    or abs(gst - inv["gst"]) > 0.01
                    or abs(r2(inv["subtotal"] + inv["gst"]) - inv["total"]) > 0.01
                ):
                    issues.add("arithmetic_error")
            result[name] = {"status": "hold" if issues else "approve", "issues": sorted(issues)}
        return {"invoices": result}

    # ------------------------------------------------------------------ grade
    @safe_grade
    def grade(self, answer: Any, truth: dict[str, Any]) -> Grade:
        got = as_dict(as_dict(answer, "answer").get("invoices"), "invoices")
        checks: list[Check] = []
        for name, want in truth["invoices"].items():
            entry = got.get(name)
            if not isinstance(entry, dict):
                checks.append(Check(f"{name}:status", False, "missing"))
                checks.append(Check(f"{name}:issues", False, "missing"))
                continue
            checks.append(
                Check(f"{name}:status", entry.get("status") == want["status"], f"expected {want['status']}, got {entry.get('status')!r}")
            )
            checks.append(set_check(f"{name}:issues", entry.get("issues"), want["issues"]))
        extra = sorted(set(got) - set(truth["invoices"]))
        if extra:
            raise GradeError(f"answer names invoices that do not exist: {extra}")
        return Grade(tuple(checks))


def _parse_invoice(text: str) -> dict[str, Any]:
    lines = text.splitlines()
    vendor = lines[1].strip()
    m = re.search(r"Invoice No:\s*(.+?)\s{2,}Date:\s*(.+)$", text, re.MULTILINE)
    assert m, "invoice header not found"
    inv_no = m[1].strip()
    po = re.search(r"(?:PO No:|order no\.|P\.O\. #)\s*(\d{4})", text)
    assert po
    items = []
    for row in lines:
        parts = re.split(r"\s{2,}", row.strip())
        if len(parts) != 5 or not parts[0].isdigit():
            continue
        code = parts[1].split()[0]
        items.append({"code": code, "qty": int(parts[2]), "rate": parse_inr(parts[3]), "amount": parse_inr(parts[4])})

    def money(label: str) -> float:
        mm = re.search(rf"^{label}.*?:\s*(.+)$", text, re.MULTILINE)
        assert mm, label
        return parse_inr(mm[1])

    gst_pct = int(re.search(r"GST @ (\d+)%", text)[1])  # type: ignore[index]
    rec = re.search(r"Received at office:\s*(.+)$", text, re.MULTILINE)
    assert rec
    return {
        "vendor": vendor,
        "inv_no": inv_no,
        "po_no": int(po[1]),
        "lines": items,
        "subtotal": money("Sub Total"),
        "gst": money("GST @"),
        "total": money("Grand Total"),
        "gst_pct": gst_pct,
        "received": parse_date(rec[1]),
    }


POLICY = """# Accounts payable policy (Meridian Event Services)

An invoice is **approved** only if every check passes; otherwise it is put on **hold**.
Report every issue that applies, using these codes:

| code | rule |
|---|---|
| `no_po` | The PO number on the invoice is not in `purchase_orders.csv` (or an item code is not on that PO). |
| `price_above_po` | Any line's rate is higher than the PO rate for that item. A lower rate is fine. |
| `qty_exceeds_receipt` | Any line bills more units than the godown accepted for that PO and item, summed over all GRNs. Lots marked REJECTED were sent back and do not count. |
| `gst_rate_mismatch` | The GST % on the invoice differs from the PO. |
| `arithmetic_error` | A line amount is not qty x rate, the sub total is not the sum of lines, GST is not sub total x rate (rounded to paise), or the grand total is not sub total + GST. |
| `duplicate_invoice` | Same vendor and same vendor invoice number as another invoice, comparing letters and digits only, ignoring case and treating `2026-27` and `26-27` as the same year. The copy stamped as received **later** is the duplicate; report only `duplicate_invoice` for it. The earlier copy is judged on its own merits. |

When an invoice has `no_po`, report only `no_po` for it.
"""

PROMPT = """# Task: three-way match of supplier invoices

You work in accounts payable. {n} supplier invoices arrived this week (scanned to text in `invoices/`).
Match each one against `purchase_orders.csv` and the godown's register `goods_receipts.txt`,
following `ap_policy.md`.

Write `answer.json` in this exact shape, with one entry per invoice file:

```json
{{
  "invoices": {{
    "invoices/scan_01.txt": {{"status": "approve", "issues": []}},
    "invoices/scan_02.txt": {{"status": "hold", "issues": ["price_above_po"]}}
  }}
}}
```

`status` is `approve` or `hold`. `issues` uses only the codes defined in the policy.
"""
