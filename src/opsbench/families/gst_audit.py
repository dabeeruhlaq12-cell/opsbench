"""GST audit of outgoing sales invoices.

Before filing the monthly return, the accounts desk of an event-rental company
re-checks every tax invoice it issued: was the right rate charged for the
invoice date, were the right tax heads used for the place of supply, was tax
charged on the value after discount, and does the arithmetic add up.

The rule set is a **simplified, self-contained benchmark rule set** written into
the workspace (``gst_rules.md``). The rates are invented for this benchmark and
are not a statement of real statutory rates; nothing here is tax advice.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import random
import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from opsbench.core import Check, Family, Grade, GradeError, as_dict, equal_check, money_check, safe_grade, set_check
from opsbench.fmt import parse_date, parse_inr, r2, render_date, render_inr
from opsbench.names import CITIES, VENUES, firm, gstin, unique

SELLER = "Meridian Event Services Pvt. Ltd."
SELLER_STATE = "23"
RATES = (5, 12, 18, 28)

# category, description variants, kind, base unit price, qty choices
CATEGORIES = (
    (
        "DOME",
        ("Dome tent rental", "German hangar / dome hire", "Dome tent hire (per sq ft)"),
        "service",
        38,
        (1200, 2400, 3000, 4500, 6000),
    ),
    ("SHAM", ("Shamiana & pandal rental", "Shamiyana hire", "Pandal + shamiana rent"), "service", 22, (800, 1500, 2000, 3200)),
    ("COOL", ("Air cooler rental (per day)", "Desert cooler hire", "Cooler on rent"), "service", 650, (10, 20, 25, 40, 60)),
    ("FURN", ("Furniture rental - chairs/tables", "Chair & table hire", "Furniture on rent"), "service", 18, (200, 300, 500, 800)),
    ("LITE", ("Lighting & electrical setup", "Light + electrical work", "LED lighting setup"), "service", 2400, (4, 6, 8, 12)),
    ("MGMT", ("Event management fee", "Event coordination charges", "Management service fee"), "service", 15000, (1, 2, 3)),
    ("CART", ("Transport / cartage", "Cartage (tempo + loading)", "Transportation charges"), "service", 3500, (1, 2, 3, 4)),
    ("PADS", ("Cooler pads - sale", "Honeycomb cooler pad (sold)", "Cooler pad sale"), "goods", 240, (10, 20, 30, 50)),
)
CAT_BY_CODE = {c[0]: c for c in CATEGORIES}

STATES = {
    "23": ("Madhya Pradesh", ("MP", "M.P.", "Madhya Prdesh")),
    "08": ("Rajasthan", ("RJ", "Raj.", "Rajastan")),
    "24": ("Gujarat", ("GJ", "Gujrat", "Guj.")),
    "27": ("Maharashtra", ("MH", "Maharastra", "M'rashtra")),
    "09": ("Uttar Pradesh", ("UP", "U.P.", "Uttar Prdesh")),
    "07": ("Delhi", ("DL", "New Delhi", "NCT Delhi")),
}

ISSUES = ("wrong_rate", "wrong_tax_head", "discount_not_applied", "arithmetic_error")

NOTES = (
    "Note: 50% advance recd by NEFT, baaki event ke baad.",
    "Note: rates as per whatsapp confirmation.",
    "Payment within 15 days pls. Thank you for your business!",
    "Note: damage/shortage if any will be billed seperately.",
    "Note: setup 1 din pehle, dismantle next day.",
    "E. & O.E.",
)


def tax_amount(base: float, pct: float) -> float:
    """Tax on ``base`` at ``pct`` percent, rounded half-up to paise."""
    value = Decimal(str(base)) * Decimal(str(pct)) / Decimal(100)
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def pct_text(pct: float) -> str:
    return f"{pct:g}"


def heads_for(groups: dict[int, float], intra: bool) -> dict[str, float]:
    """Total CGST/SGST/IGST for taxable value grouped by full GST rate."""
    out = {"cgst": 0.0, "sgst": 0.0, "igst": 0.0}
    for rate, base in sorted(groups.items()):
        if intra:
            half = tax_amount(base, rate / 2)
            out["cgst"] = r2(out["cgst"] + half)
            out["sgst"] = r2(out["sgst"] + half)
        else:
            out["igst"] = r2(out["igst"] + tax_amount(base, rate))
    return out


class GstAudit(Family):
    id = "gst_audit"
    title = "GST audit of sales invoices"
    category = "tax compliance"
    summary = "Re-check outgoing tax invoices against a dated rate card and place-of-supply rules; flag and correct every GST error."

    # ------------------------------------------------------------------ generate
    def generate(self, rng: random.Random, difficulty: int) -> tuple[str, dict[str, str], dict[str, Any]]:
        n_invoices = {1: 4, 2: 7, 3: 10}[difficulty]
        n_bad = {1: 2, 2: 4, 3: 6}[difficulty]
        n_changes = {1: 0, 2: 1, 3: 2}[difficulty]
        p_unregistered = {1: 0.0, 2: 0.3, 3: 0.4}[difficulty]
        lines_range = {1: (1, 2), 2: (1, 3), 3: (2, 4)}[difficulty]

        period_start = dt.date(2027, rng.choice([1, 4, 7, 10]), 1)
        period_days = 60
        cats = rng.sample(CATEGORIES, {1: 5, 2: 6, 3: 8}[difficulty])
        codes_used: set[str] = set()
        card: list[dict[str, Any]] = []
        rate_history: dict[str, list[tuple[dt.date, int]]] = {}
        sac: dict[str, str] = {}
        fy_start = dt.date(period_start.year - (1 if period_start.month < 4 else 0), 4, 1)
        for cat in cats:
            code = cat[0]
            while True:
                hs = f"99{rng.randrange(10000):04d}" if cat[2] == "service" else f"{rng.randrange(3900, 9700):04d}"
                if hs not in codes_used:
                    codes_used.add(hs)
                    break
            sac[code] = hs
            rate = rng.choice(RATES)
            rate_history[code] = [(fy_start, rate)]
        changed = [c[0] for c in rng.sample(cats, n_changes)]
        for code in changed:
            eff = period_start + dt.timedelta(days=rng.randrange(20, 41))
            new_rate = rng.choice([r for r in RATES if r != rate_history[code][0][1]])
            rate_history[code].append((eff, new_rate))
        for cat in cats:
            for eff, rate in rate_history[cat[0]]:
                card.append({"cat": cat[0], "desc": cat[1][0], "sac": sac[cat[0]], "rate": rate, "eff": eff})

        def rate_on(code: str, day: dt.date) -> int:
            return max((e, r) for e, r in rate_history[code] if e <= day)[1]

        buyers = unique(rng, firm, n_invoices)
        bad_slots = set(rng.sample(range(n_invoices), n_bad))
        inv_numbers = sorted(rng.sample(range(100, 999), n_invoices))
        dates = sorted(period_start + dt.timedelta(days=rng.randrange(period_days)) for _ in range(n_invoices))

        files: dict[str, str] = {}
        truth: dict[str, Any] = {"invoices": {}}
        order = list(range(n_invoices))
        rng.shuffle(order)
        for k in range(n_invoices):
            date = dates[k]
            city, _, venue_code = rng.choice(CITIES)
            registered = rng.random() >= p_unregistered
            if registered:
                buyer_state = venue_code if rng.random() < 0.6 else rng.choice(sorted(STATES))
                buyer_gstin = gstin(rng, buyer_state)
                pos = buyer_state
            else:
                buyer_gstin = None
                pos = venue_code
            intra = pos == SELLER_STATE

            n_lines = rng.randint(*lines_range)
            picked = rng.sample(cats, min(n_lines, len(cats)))
            if changed and rng.random() < 0.5 and not any(c[0] in changed for c in picked):
                picked[0] = CAT_BY_CODE[rng.choice(changed)]
                # keep categories unique within an invoice
                seen: list[tuple[Any, ...]] = []
                for c in picked:
                    if c not in seen:
                        seen.append(c)
                picked = seen
            lines = []
            for cat in picked:
                code = cat[0]
                qty = rng.choice(cat[4])
                price = float(round(cat[3] * rng.uniform(0.85, 1.2), 0 if cat[3] >= 100 else 1))
                gross = r2(qty * price)
                disc_text, disc_amt = "-", 0.0
                if rng.random() < 0.4:
                    if rng.random() < 0.5:
                        pct = rng.choice([5, 10, 12, 15])
                        disc_text, disc_amt = f"{pct}%", r2(gross * pct / 100)
                    else:
                        disc_amt = float(max(100, int(gross * rng.uniform(0.03, 0.12)) // 100 * 100))
                        disc_text = render_inr(disc_amt, rng)
                correct = rate_on(code, date)
                lines.append(
                    {
                        "code": code,
                        "desc": rng.choice(cat[1]),
                        "sac": sac[code],
                        "qty": qty,
                        "price": price,
                        "gross": gross,
                        "disc_text": disc_text,
                        "disc": disc_amt,
                        "taxable": r2(gross - disc_amt),
                        "rate": correct,
                        "printed_rate": correct,
                    }
                )

            issues: list[str] = []
            if k in bad_slots:
                pool_issues = ["wrong_rate", "wrong_tax_head", "arithmetic_error"]
                if any(line["disc"] > 0 for line in lines):
                    pool_issues.append("discount_not_applied")
                count = 2 if (difficulty == 3 and rng.random() < 0.4) else 1
                issues = sorted(rng.sample(pool_issues, count))

            if "wrong_rate" in issues:
                line = rng.choice(lines)
                history = [r for _, r in rate_history[line["code"]] if r != line["rate"]]
                if history:  # the classic slip: the rate from the other side of the change date
                    line["printed_rate"] = history[0]
                else:
                    line["printed_rate"] = rng.choice([r for r in RATES if r != line["rate"]])

            printed_intra = intra != ("wrong_tax_head" in issues)
            groups: dict[int, dict[str, float]] = {}
            for line in lines:
                g = groups.setdefault(line["printed_rate"], {"gross": 0.0, "taxable": 0.0})
                g["gross"] = r2(g["gross"] + line["gross"])
                g["taxable"] = r2(g["taxable"] + line["taxable"])
            bases = {rate: g["taxable"] for rate, g in groups.items()}
            if "discount_not_applied" in issues:
                candidates = sorted(rate for rate, g in groups.items() if g["gross"] != g["taxable"])
                chosen = rng.choice(candidates)
                bases[chosen] = groups[chosen]["gross"]

            tax_lines: list[list[Any]] = []
            for rate in sorted(bases):
                base = bases[rate]
                if printed_intra:
                    half = rate / 2
                    amount = tax_amount(base, half)
                    tax_lines.append(["CGST", half, base, amount])
                    tax_lines.append(["SGST", half, base, amount])
                else:
                    tax_lines.append(["IGST", rate, base, tax_amount(base, rate)])
            taxable_total = r2(sum(line["taxable"] for line in lines))
            grand = r2(taxable_total + sum(t[3] for t in tax_lines))
            if "arithmetic_error" in issues:
                delta = rng.choice([1, 10, 90, 100, -100, 450, 1000, -10])
                if rng.random() < 0.6:
                    j = rng.randrange(len(tax_lines))
                    if tax_lines[j][3] + delta < 1:
                        delta = abs(delta)
                    tax_lines[j][3] = r2(tax_lines[j][3] + delta)
                    grand = r2(taxable_total + sum(t[3] for t in tax_lines))
                else:
                    grand = r2(grand + delta)

            correct_groups: dict[int, float] = {}
            for line in lines:
                correct_groups[line["rate"]] = r2(correct_groups.get(line["rate"], 0.0) + line["taxable"])
            heads = heads_for(correct_groups, intra)

            name = f"invoices/inv_{order[k] + 1:02d}.txt"
            state_name = STATES[venue_code][0]
            if difficulty >= 2 and rng.random() < 0.5:
                state_name = rng.choice(STATES[venue_code][1])
            inv = {
                "no": f"MES/{period_start.year % 100}-{period_start.year % 100 + 1}/{inv_numbers[k]:04d}",
                "date": date,
                "buyer": buyers[k],
                "buyer_gstin": buyer_gstin,
                "venue": f"{rng.choice(VENUES)}, {city}, {state_name}",
                "lines": lines,
                "taxable_total": taxable_total,
                "tax_lines": tax_lines,
                "grand": grand,
            }
            files[name] = self._render_invoice(rng, inv)
            truth["invoices"][name] = {"correct": not issues, "issues": issues, **heads}

        truth["invoices"] = dict(sorted(truth["invoices"].items()))
        files["rate_card.csv"] = self._render_card(card)
        files["state_codes.csv"] = self._render_states()
        files["gst_rules.md"] = RULES
        prompt = PROMPT.format(n=n_invoices)
        return prompt, dict(sorted(files.items())), truth

    @staticmethod
    def _render_card(card: list[dict[str, Any]]) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(["category", "description", "hsn_sac", "gst_rate_pct", "effective_from"])
        for row in sorted(card, key=lambda r: (r["cat"], r["eff"])):
            writer.writerow([row["cat"], row["desc"], row["sac"], row["rate"], row["eff"].strftime("%d/%m/%Y")])
        return buf.getvalue()

    @staticmethod
    def _render_states() -> str:
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(["state_code", "state_name", "also_written_as"])
        for code in sorted(STATES):
            name, aliases = STATES[code]
            writer.writerow([code, name, "; ".join(aliases)])
        return buf.getvalue()

    @staticmethod
    def _render_invoice(rng: random.Random, inv: dict[str, Any]) -> str:
        gst_text = inv["buyer_gstin"] or rng.choice(["URP (unregistered)", "N/A", "--", "Unregistered"])
        out = [
            "TAX INVOICE                                    (Original for Recipient)",
            SELLER,
            "Sanwer Road Industrial Area, Indore (M.P.)",
            f"GSTIN: {SELLER_STATE}AAKCM{rng.randrange(1000, 9999)}Q1Z{rng.choice('0123456789')}     State: Madhya Pradesh (23)",
            f"Invoice No: {inv['no']}        Date: {render_date(inv['date'], rng)}",
            f"Bill To: {inv['buyer']}",
            f"Buyer GSTIN: {gst_text}",
            f"Event venue: {inv['venue']}",
            "-" * 100,
            f"{'Sr':<3}  {'Description':<36}  {'HSN/SAC':<8}  {'Qty':>6}  {'Rate':>12}  {'Amount':>14}  {'Disc':>12}  {'GST%':>5}",
        ]
        for i, line in enumerate(inv["lines"], 1):
            out.append(
                f"{i:<3}  {line['desc']:<36}  {line['sac']:<8}  {line['qty']:>6}  {render_inr(line['price'], rng):>12}  "
                f"{render_inr(line['gross'], rng):>14}  {line['disc_text']:>12}  {str(line['printed_rate']) + '%':>5}"
            )
        out.append("-" * 100)
        out.append(f"Taxable value: {render_inr(inv['taxable_total'], rng)}")
        for head, pct, base, amount in inv["tax_lines"]:
            out.append(f"{head} @ {pct_text(pct)}% on {render_inr(base, rng)} : {render_inr(amount, rng)}")
        out.append(f"Grand Total: {render_inr(inv['grand'], rng)}")
        out.append("")
        out.append(rng.choice(NOTES))
        return "\n".join(out) + "\n"

    # ------------------------------------------------------------------ solve
    def solve(self, files: dict[str, str]) -> dict[str, Any]:
        history: dict[str, list[tuple[dt.date, int]]] = {}
        for row in csv.DictReader(io.StringIO(files["rate_card.csv"])):
            history.setdefault(row["hsn_sac"].strip(), []).append((parse_date(row["effective_from"]), int(row["gst_rate_pct"])))
        state_lookup: dict[str, str] = {}
        for row in csv.DictReader(io.StringIO(files["state_codes.csv"])):
            names = [row["state_name"], *row["also_written_as"].split(";")]
            for n in names:
                state_lookup[_norm(n)] = row["state_code"].strip()

        result: dict[str, Any] = {}
        for name in sorted(f for f in files if f.startswith("invoices/")):
            inv = _parse_invoice(files[name])
            m = re.fullmatch(r"(\d{2})[A-Z]{5}\d{4}[A-Z]1Z[0-9A-Z]", inv["buyer_gstin"])
            pos = m[1] if m else state_lookup[_norm(inv["venue"].rsplit(",", 1)[1])]
            intra = pos == SELLER_STATE

            issues: set[str] = set()
            correct_groups: dict[int, float] = {}
            printed: dict[int, dict[str, float]] = {}
            for line in inv["lines"]:
                rate = max(e for e in history[line["sac"]] if e[0] <= inv["date"])[1]
                if line["rate"] != rate:
                    issues.add("wrong_rate")
                taxable = r2(line["gross"] - line["disc"])
                correct_groups[rate] = r2(correct_groups.get(rate, 0.0) + taxable)
                g = printed.setdefault(line["rate"], {"gross": 0.0, "taxable": 0.0})
                g["gross"] = r2(g["gross"] + line["gross"])
                g["taxable"] = r2(g["taxable"] + taxable)
                if abs(r2(line["qty"] * line["price"]) - line["gross"]) > 0.005:
                    issues.add("arithmetic_error")

            heads_used = {t["head"] for t in inv["taxes"]}
            if (intra and "IGST" in heads_used) or (not intra and heads_used & {"CGST", "SGST"}):
                issues.add("wrong_tax_head")
            for t in inv["taxes"]:
                full = t["pct"] * 2 if t["head"] in ("CGST", "SGST") else t["pct"]
                group = printed.get(round(full))
                if group is None:
                    issues.add("arithmetic_error")
                elif abs(t["base"] - group["taxable"]) > 0.005:
                    if abs(t["base"] - group["gross"]) <= 0.005:
                        issues.add("discount_not_applied")
                    else:
                        issues.add("arithmetic_error")
                if abs(tax_amount(t["base"], t["pct"]) - t["amount"]) > 0.005:
                    issues.add("arithmetic_error")
            taxable_total = r2(sum(r2(line["gross"] - line["disc"]) for line in inv["lines"]))
            if abs(taxable_total - inv["taxable_total"]) > 0.005:
                issues.add("arithmetic_error")
            if abs(r2(inv["taxable_total"] + sum(t["amount"] for t in inv["taxes"])) - inv["grand"]) > 0.005:
                issues.add("arithmetic_error")
            result[name] = {"correct": not issues, "issues": sorted(issues), **heads_for(correct_groups, intra)}
        return {"invoices": result}

    # ------------------------------------------------------------------ grade
    @safe_grade
    def grade(self, answer: Any, truth: dict[str, Any]) -> Grade:
        got = as_dict(as_dict(answer, "answer").get("invoices"), "invoices")
        extra = sorted(set(got) - set(truth["invoices"]))
        if extra:
            raise GradeError(f"answer names invoices that do not exist: {extra}")
        checks: list[Check] = []
        for name, want in truth["invoices"].items():
            entry = got.get(name)
            if not isinstance(entry, dict):
                for field in ("correct", "cgst", "sgst", "igst", "issues"):
                    checks.append(Check(f"{name}:{field}", False, "missing"))
                continue
            checks.append(equal_check(f"{name}:correct", entry.get("correct"), want["correct"]))
            for head in ("cgst", "sgst", "igst"):
                checks.append(money_check(f"{name}:{head}", entry.get(head), want[head]))
            checks.append(set_check(f"{name}:issues", entry.get("issues"), want["issues"]))
        return Grade(tuple(checks))


def _norm(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


def _parse_invoice(text: str) -> dict[str, Any]:
    head = re.search(r"Invoice No:\s*(\S+)\s+Date:\s*(.+)$", text, re.MULTILINE)
    buyer = re.search(r"^Buyer GSTIN:\s*(.*)$", text, re.MULTILINE)
    venue = re.search(r"^Event venue:\s*(.*)$", text, re.MULTILINE)
    assert head and buyer and venue
    lines = []
    for row in text.splitlines():
        parts = re.split(r"\s{2,}", row.strip())
        if len(parts) != 8 or not parts[0].isdigit():
            continue
        disc_text = parts[6]
        gross = parse_inr(parts[5])
        if disc_text == "-":
            disc = 0.0
        elif disc_text.endswith("%"):
            disc = r2(gross * float(disc_text[:-1]) / 100)
        else:
            disc = parse_inr(disc_text)
        lines.append(
            {
                "sac": parts[2],
                "qty": int(parts[3]),
                "price": parse_inr(parts[4]),
                "gross": gross,
                "disc": disc,
                "rate": int(parts[7].rstrip("%")),
            }
        )
    taxes = []
    for m in re.finditer(r"^(CGST|SGST|IGST) @ ([\d.]+)% on (.+?) : (.+)$", text, re.MULTILINE):
        taxes.append({"head": m[1], "pct": float(m[2]), "base": parse_inr(m[3]), "amount": parse_inr(m[4])})
    taxable = re.search(r"^Taxable value:\s*(.+)$", text, re.MULTILINE)
    grand = re.search(r"^Grand Total:\s*(.+)$", text, re.MULTILINE)
    assert taxable and grand
    return {
        "date": parse_date(head[2].strip()),
        "buyer_gstin": buyer[1].strip(),
        "venue": venue[1].strip(),
        "lines": lines,
        "taxes": taxes,
        "taxable_total": parse_inr(taxable[1]),
        "grand": parse_inr(grand[1]),
    }


RULES = """# GST rules for this audit (simplified benchmark rule set)

> **This is a simplified, self-contained rule set written for the OpsBench benchmark.**
> The rates in `rate_card.csv` are invented for this exercise and are not a statement
> of real statutory GST rates. Nothing here is tax advice. Apply these rules exactly
> as written, even where you believe real-world law differs.

The seller is Meridian Event Services Pvt. Ltd., registered in state code **23**.

## 1. Rate
Each invoice line carries an HSN/SAC code. Look it up in `rate_card.csv`. A code may
have more than one row: use the row with the latest `effective_from` that is **on or
before the invoice date**. The invoice date decides, not the event date or payment date.

## 2. Place of supply and tax heads
* If the buyer shows a GSTIN, the place of supply is the first two digits of that GSTIN.
* If the buyer has no GSTIN (written as URP, Unregistered, N/A, `--` and so on), the place
  of supply is the state of the event venue. Venue states are written loosely; map them to
  a code with `state_codes.csv` (`also_written_as` lists the spellings seen in our books).
* Place of supply **23** (same as the seller): charge **CGST and SGST, each at half** the rate.
* Any other place of supply: charge **IGST at the full rate**.

## 3. Taxable value and rounding
* Line amount = qty x rate. A line discount (a percentage of the line amount, or a rupee
  amount) is deducted from the line amount; the result is the line's taxable value.
  A percentage discount is rounded to paise.
* Group the lines by GST rate. For each rate, the tax base is the sum of the taxable
  values of the lines at that rate. Each tax head for that rate = base x head rate,
  rounded half-up to paise. An invoice's CGST (or SGST, or IGST) is the sum over its rates.
* Grand total = total taxable value + all tax amounts.

## 4. Issue codes
Report every issue that applies to an invoice:

| code | meaning |
|---|---|
| `wrong_rate` | Some line shows a GST% different from the rate card rate applicable on the invoice date. |
| `wrong_tax_head` | The invoice charges IGST where CGST+SGST is due, or CGST/SGST where IGST is due. |
| `discount_not_applied` | A tax line's base ("on ...") is the pre-discount amount of the lines at that GST% instead of their taxable value. |
| `arithmetic_error` | A tax amount is not its printed base x printed %, the taxable value is not the sum of the lines after discount, or the grand total is not taxable value + taxes. |

Judge `discount_not_applied` and `arithmetic_error` against the GST% **printed** on the
invoice's lines, even when that printed rate is itself wrong.

An invoice is `correct` only if it has no issues.
"""

PROMPT = """# Task: GST audit of our sales invoices

You are on the accounts desk of Meridian Event Services. Before filing the return, re-check the
{n} sales invoices we issued this period (text copies in `invoices/`). Use `rate_card.csv`,
`state_codes.csv` and the rules in `gst_rules.md` (a simplified benchmark rule set; apply it exactly).

For every invoice, report whether it is correct, the CGST, SGST and IGST that **should** have been
charged under the rules (0 for a head that does not apply), and the issue codes that apply.

Write `answer.json` in this exact shape, with one entry per invoice file:

```json
{{
  "invoices": {{
    "invoices/inv_01.txt": {{"correct": true, "cgst": 4050.0, "sgst": 4050.0, "igst": 0, "issues": []}},
    "invoices/inv_02.txt": {{"correct": false, "cgst": 0, "sgst": 0, "igst": 1296.0, "issues": ["wrong_tax_head"]}}
  }}
}}
```

Amounts are rupees (numbers). `issues` uses only the codes defined in `gst_rules.md`.
"""
