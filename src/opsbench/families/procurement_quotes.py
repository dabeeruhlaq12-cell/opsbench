"""Procurement: choose suppliers from messy quotations.

The purchase desk sent an enquiry for a handful of items needed at a site by a
fixed date. Vendors replied in their own formats: prices per piece, per dozen,
per bundle or per kg; GST included or extra; freight included ("FOR site") or
charged per truck trip; minimum order quantities; partial stock; lead times; and
validity dates. The agent must pick one vendor per item to minimise the total
landed cost, which is a joint decision because freight is charged per vendor on
the combined weight of everything bought from that vendor.
"""

from __future__ import annotations

import datetime as dt
import itertools
import math
import random
import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from opsbench.core import Check, Family, Grade, GradeError, as_dict, equal_check, money_check, safe_grade
from opsbench.fmt import parse_date, parse_inr, r2, render_date, render_inr
from opsbench.names import CITIES, FIRM_CORE, FIRM_PREFIX, unique

BUYER = "Meridian Event Services Pvt. Ltd."

# name, description variants, kg per piece, base price per piece, quantity choices
ITEMS = (
    ("Aluminium pipe 3m", ("Alu pipe 3 mtr", "Aluminium pipe 3m", "Al. pipe 3 metre"), "2.4", 520, (120, 150, 200, 240, 300)),
    ("MS base plate 150mm", ("M.S. base plate 150mm", "MS plate 150 mm", "Base plate (MS) 150mm"), "1.8", 140, (100, 160, 200, 250)),
    ("Folding chair (steel)", ("Steel folding chair", "Folding chair steel", "Chair folding (MS)"), "4.5", 430, (100, 150, 200, 300)),
    ("Nut-bolt set M12", ("M12 nut bolt set", "Nut bolt M12 (set)", "Nut-bolt M-12"), "0.15", 32, (400, 500, 600, 800, 1000)),
    (
        "Shamiana panel 10x10 ft",
        ("Shamiana kanat 10x10", "Shamiyana panel 10*10", "Shamiana cloth panel 10x10"),
        "6",
        950,
        (40, 50, 60, 80),
    ),
    ("Ratchet strap 5m", ("Ratchet belt 5 mtr", "Ratchet strap 5m", "Tie-down strap 5m"), "0.9", 260, (60, 80, 100, 120)),
    ("Cooler pad honeycomb", ("Honeycomb pad", "Cooler pad (honeycomb)", "Cellulose cooler pad"), "1.2", 185, (100, 150, 200)),
)

SUPPLIER_TRADES = ("Traders", "Enterprises", "Suppliers", "Hardware", "Steel Works", "Fabricators", "Agencies")


def supplier(rng: random.Random) -> str:
    return f"{rng.choice(FIRM_PREFIX)} {rng.choice(FIRM_CORE)} {rng.choice(SUPPLIER_TRADES)}"


TRUCKS = (1000, 1500, 2000, 3000, 5000)
UNITS = ("pc", "dozen", "bundle", "kg")


def dec(x: Any) -> Decimal:
    return Decimal(str(x))


def money(x: Decimal) -> float:
    return float(x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def pieces_to_buy(need: int, unit: str, pack: int, moq_pieces: int) -> int:
    pieces = max(need, moq_pieces)
    if unit in ("dozen", "bundle"):
        pieces = math.ceil(pieces / pack) * pack
    return pieces


def material_cost(pieces: int, unit: str, pack: int, price: float, kg: str, gst_extra: int | None) -> float:
    """Cost of ``pieces`` (already rounded to whole packs), GST included."""
    if unit == "pc":
        base = dec(pieces) * dec(price)
    elif unit in ("dozen", "bundle"):
        base = dec(pieces // pack) * dec(price)
    else:  # kg
        base = dec(pieces) * dec(kg) * dec(price)
    cost = money(base)
    if gst_extra:
        cost = r2(cost + money(dec(cost) * dec(gst_extra) / dec(100)))
    return cost


def best_assignments(
    options: dict[str, dict[str, dict[str, Any]]], freight: dict[str, tuple[float, float] | None]
) -> list[tuple[float, tuple[str, ...]]]:
    """Enumerate every assignment (one feasible vendor per item); return sorted (total, choice)."""
    items = sorted(options)
    results: list[tuple[float, tuple[str, ...]]] = []
    for combo in itertools.product(*(sorted(options[i]) for i in items)):
        total = Decimal(0)
        weight: dict[str, Decimal] = {}
        for item, vendor in zip(items, combo, strict=True):
            opt = options[item][vendor]
            total += dec(opt["cost"])
            weight[vendor] = weight.get(vendor, Decimal(0)) + dec(opt["weight"])
        for vendor, kg in weight.items():
            terms = freight[vendor]
            if terms is not None:
                per_trip, capacity = terms
                total += dec(math.ceil(kg / dec(capacity))) * dec(per_trip)
        results.append((money(total), combo))
    results.sort()
    return results


class ProcurementQuotes(Family):
    id = "procurement_quotes"
    title = "Supplier selection from messy quotations"
    category = "procurement"
    summary = "Normalise quotes in mixed units, GST and freight terms; respect MOQ, stock, lead time and validity; pick the cheapest landed-cost vendor per item."

    # ------------------------------------------------------------------ generate
    def generate(self, rng: random.Random, difficulty: int) -> tuple[str, dict[str, str], dict[str, Any]]:
        for _ in range(200):
            built = self._attempt(rng, difficulty)
            if built is not None:
                return built
        raise RuntimeError("could not build an instance with a unique optimum")

    def _attempt(self, rng: random.Random, difficulty: int) -> tuple[str, dict[str, str], dict[str, Any]] | None:
        n_items = {1: 2, 2: 3, 3: 4}[difficulty]
        n_vendors = {1: 3, 2: rng.randint(4, 5), 3: rng.randint(5, 6)}[difficulty]
        items = rng.sample(ITEMS, n_items)
        items.sort(key=lambda it: it[0])
        needs = {it[0]: rng.choice(it[4]) for it in items}
        order_date = dt.date(2027, 1, 1) + dt.timedelta(days=rng.randrange(300))
        days_available = rng.randint(7, 14)
        need_by = order_date + dt.timedelta(days=days_available)
        site_city = rng.choice(CITIES)[0]
        infeasible = None
        if difficulty == 3 and rng.random() < 0.45:
            infeasible = rng.choice(items)[0]

        vendors = unique(rng, supplier, n_vendors)
        vendor_cities = [rng.choice(CITIES)[0] for _ in vendors]
        expired = set()
        if difficulty >= 2:
            expired.add(rng.randrange(n_vendors))

        quotes: list[dict[str, Any]] = []
        for v, name in enumerate(vendors):
            quote_date = order_date - dt.timedelta(days=rng.randint(3, 20))
            if v in expired:
                valid_till = order_date - dt.timedelta(days=rng.randint(1, 5))
            else:
                valid_till = order_date + dt.timedelta(days=rng.randint(0, 20))
            gst_extra = rng.choice([None, 18, 18, 12]) if difficulty >= 2 or rng.random() < 0.5 else None
            freight_included = rng.random() < 0.35
            freight = None if freight_included else (float(rng.choice([2500, 3500, 4200, 5500, 6800, 8000])), float(rng.choice(TRUCKS)))
            base_lead = rng.randint(2, days_available + (4 if difficulty >= 2 else 1))
            quoted = rng.sample(items, rng.randint(max(1, n_items - 2), n_items))
            lines = []
            for it in sorted(quoted, key=lambda x: x[0]):
                unit = rng.choice(["pc", "pc", "dozen"]) if difficulty == 1 else rng.choice(UNITS)
                pack = {"pc": 1, "dozen": 12, "bundle": rng.choice([25, 50]), "kg": 1}[unit]
                per_piece = it[3] * rng.uniform(0.78, 1.22)
                if gst_extra is None:
                    per_piece *= 1.15  # inclusive quotes look higher
                if unit == "pc":
                    price = round(per_piece, 0 if per_piece >= 100 else 1)
                elif unit in ("dozen", "bundle"):
                    price = round(per_piece * pack / 5) * 5
                else:
                    price = round(per_piece / float(it[2]), 1)
                moq_text, moq_pieces = None, 0
                if rng.random() < (0.25 if difficulty == 1 else 0.45):
                    target = int(needs[it[0]] * rng.choice([0.5, 0.8, 1.1, 1.25, 1.5]))
                    if unit == "pc":
                        n = max(10, target // 10 * 10)
                        moq_text, moq_pieces = f"MOQ {n} pcs", n
                    elif unit == "dozen":
                        n = max(1, target // 12)
                        moq_text, moq_pieces = f"Min order {n} dozen", n * 12
                    elif unit == "bundle":
                        n = max(1, target // pack)
                        moq_text, moq_pieces = f"minimum {n} bundles", n * pack
                    else:
                        n = max(50, int(target * float(it[2])) // 50 * 50)
                        moq_text, moq_pieces = f"min order {n} kg", math.ceil(dec(n) / dec(it[2]))
                stock = None
                if difficulty >= 2 and rng.random() < 0.3:
                    s = int(needs[it[0]] * rng.choice([0.5, 0.7, 0.9])) // 10 * 10
                    balance = rng.choice([None, base_lead + rng.randint(2, 8)])
                    stock = (s, balance)
                lines.append(
                    {
                        "item": it,
                        "unit": unit,
                        "pack": pack,
                        "price": float(price),
                        "moq_text": moq_text,
                        "moq": moq_pieces,
                        "stock": stock,
                        "desc": rng.choice(it[1]),
                    }
                )
            quotes.append(
                {
                    "vendor": name,
                    "city": vendor_cities[v],
                    "quote_date": quote_date,
                    "valid_till": valid_till,
                    "gst_extra": gst_extra,
                    "freight": freight,
                    "lead": base_lead,
                    "lines": lines,
                }
            )

        if infeasible is not None:
            # Every quote for this item is unusable: too slow, or not enough stock.
            for q in quotes:
                for line in q["lines"]:
                    if line["item"][0] == infeasible and q["valid_till"] >= order_date:
                        if rng.random() < 0.5:
                            line["stock"] = (int(needs[infeasible] * 0.6) // 10 * 10, None)
                        else:
                            line["stock"] = (int(needs[infeasible] * 0.5) // 10 * 10, days_available + rng.randint(1, 6))
            if sum(1 for q in quotes for line in q["lines"] if line["item"][0] == infeasible) < 2:
                return None

        options, freight_terms = self._options(
            [(q["vendor"], q["valid_till"], q["gst_extra"], q["freight"], q["lead"], q["lines"]) for q in quotes],
            needs,
            order_date,
            need_by,
        )
        for item in needs:
            if not options[item] and item != infeasible:
                return None
            if options[item] and item == infeasible:
                return None
        feasible = {i: o for i, o in options.items() if o}
        ranked = best_assignments(feasible, freight_terms)
        if len(ranked) > 1 and ranked[1][0] - ranked[0][0] < 5:
            return None
        best_total, best_combo = ranked[0]
        choices = {item: "none" for item in needs}
        choices.update(dict(zip(sorted(feasible), best_combo, strict=True)))

        files = {
            "requirement.md": self._render_requirement(rng, items, needs, order_date, need_by, site_city),
            "purchase_policy.md": POLICY,
        }
        order = list(range(len(quotes)))
        rng.shuffle(order)
        index = {it[0]: k for k, it in enumerate(items, 1)}
        for slot, q in zip(order, quotes, strict=True):
            files[f"quotes/quote_{slot + 1:02d}.txt"] = self._render_quote(rng, q, index, site_city)
        truth = {
            "choices": dict(sorted(choices.items())),
            "total_landed_cost": best_total,
            "runner_up_total": ranked[1][0] if len(ranked) > 1 else None,
        }
        prompt = PROMPT
        return prompt, dict(sorted(files.items())), truth

    @staticmethod
    def _options(quotes, needs, order_date, need_by):  # type: ignore[no-untyped-def]
        """Feasible (vendor, item) options with landed material cost and weight. Shared by generator and solver."""
        options: dict[str, dict[str, dict[str, Any]]] = {item: {} for item in needs}
        freight_terms: dict[str, tuple[float, float] | None] = {}
        for vendor, valid_till, gst_extra, freight, lead, lines in quotes:
            freight_terms[vendor] = freight
            if valid_till < order_date:
                continue
            for line in lines:
                name, kg = line["item"][0], line["item"][2]
                if name not in needs:
                    continue
                pieces = pieces_to_buy(needs[name], line["unit"], line["pack"], line["moq"])
                days = lead
                if line["stock"] is not None and pieces > line["stock"][0]:
                    if line["stock"][1] is None:
                        continue
                    days = max(lead, line["stock"][1])
                if order_date + dt.timedelta(days=days) > need_by:
                    continue
                options[name][vendor] = {
                    "cost": material_cost(pieces, line["unit"], line["pack"], line["price"], kg, gst_extra),
                    "weight": float(dec(pieces) * dec(kg)),
                }
        return options, freight_terms

    @staticmethod
    def _render_requirement(rng, items, needs, order_date, need_by, site_city) -> str:  # type: ignore[no-untyped-def]
        rows = [f"| {k} | {it[0]} | {needs[it[0]]} | {it[2]} |" for k, it in enumerate(items, 1)]
        return (
            "# Material requirement (purchase enquiry)\n\n"
            f"From: Purchase desk, {BUYER}\n"
            f"Site: event site at {site_city}\n"
            f"PO will be placed on: {render_date(order_date, rng)}\n"
            f"Material must reach site by: {render_date(need_by, rng)} (site setup starts next morning)\n\n"
            "| Sr | Item | Qty required (pcs) | Weight per pc (kg) |\n|---|---|---|---|\n" + "\n".join(rows) + "\n\n"
            "Vendors were asked to quote against these Sr numbers. Weights are from our own store records; "
            "use them for freight. Bas time pe site pe maal chahiye, late delivery is of no use.\n"
        )

    @staticmethod
    def _render_quote(rng: random.Random, q: dict[str, Any], index: dict[str, int], site_city: str) -> str:
        out = [
            f"From: {q['vendor']}, {q['city']}",
            f"To: {BUYER} (Purchase)",
            f"Quotation dt. {render_date(q['quote_date'], rng)}    Valid till: {render_date(q['valid_till'], rng)}",
            "",
            rng.choice(
                [
                    "Dear Sir, as per your enquiry our best rates are:",
                    "Respected sir, pls find our rates below.",
                    "Sir, rates as discussed on call:",
                ]
            ),
        ]
        for k, line in enumerate(q["lines"], 1):
            sr = index[line["item"][0]]
            ref = rng.choice([f"Sr.{sr}", f"Sr {sr}", f"(enq #{sr})", f"Item {sr}"])
            unit_text = {
                "pc": rng.choice(["per pc", "per piece", "per nos"]),
                "dozen": "per dozen",
                "bundle": f"per bundle of {line['pack']}",
                "kg": f"per kg (approx {line['item'][2]} kg per pc)",
            }[line["unit"]]
            out.append(f"{k}) {ref} - {line['desc']} : {render_inr(line['price'], rng)} {unit_text}")
            if line["moq_text"]:
                out.append(f"   {line['moq_text']}")
        out.append("")
        if q["gst_extra"]:
            out.append(
                rng.choice(
                    [
                        f"Prices exclusive of GST @ {q['gst_extra']}%.",
                        f"GST {q['gst_extra']}% extra.",
                        f"Above rates + GST {q['gst_extra']}%.",
                    ]
                )
            )
        else:
            out.append(rng.choice(["Rates inclusive of GST.", "All prices incl. GST.", "GST included in above rates."]))
        if q["freight"] is None:
            out.append(rng.choice([f"Freight: FOR {site_city} site (included).", f"Rates FOR site {site_city}, no extra transport."]))
        else:
            per_trip, cap = q["freight"]
            out.append(
                rng.choice(
                    [
                        f"Freight: ex-works {q['city']}. Transport extra {render_inr(per_trip, rng)} per trip (one truck takes {cap:g} kg).",
                        f"Ex-works {q['city']}; freight {render_inr(per_trip, rng)} per trip, gaadi capacity {cap:g} kg.",
                    ]
                )
            )
        out.append(
            rng.choice(
                [
                    f"Delivery: {q['lead']} days from PO.",
                    f"Dispatch + delivery within {q['lead']} days of order.",
                    f"Lead time {q['lead']} days from PO date.",
                ]
            )
        )
        for line in q["lines"]:
            if line["stock"] is None:
                continue
            sr = index[line["item"][0]]
            s, balance = line["stock"]
            if balance is None:
                out.append(f"Note: Sr.{sr} only {s} pcs in stock, no further supply this month.")
            else:
                out.append(f"Note: Sr.{sr} only {s} pcs ready stock, balance in {balance} days from PO.")
        out.append(rng.choice(["Thanking you.", "Regards.", "Waiting for your valued order."]))
        return "\n".join(out) + "\n"

    # ------------------------------------------------------------------ solve
    def solve(self, files: dict[str, str]) -> dict[str, Any]:
        req = files["requirement.md"]
        order_date = parse_date(re.search(r"PO will be placed on:\s*(.+)$", req, re.MULTILINE)[1].strip())  # type: ignore[index]
        need_by = parse_date(re.search(r"must reach site by:\s*(.+?)\s*\(", req)[1])  # type: ignore[index]
        by_sr: dict[int, tuple[str, str]] = {}
        needs: dict[str, int] = {}
        for m in re.finditer(r"^\|\s*(\d+)\s*\|\s*(.+?)\s*\|\s*(\d+)\s*\|\s*([\d.]+)\s*\|$", req, re.MULTILINE):
            by_sr[int(m[1])] = (m[2], m[4])
            needs[m[2]] = int(m[3])

        quotes = []
        for name in sorted(f for f in files if f.startswith("quotes/")):
            text = files[name]
            vendor = re.search(r"^From:\s*(.+),\s*[^,]+$", text, re.MULTILINE)[1].strip()  # type: ignore[index]
            valid_till = parse_date(re.search(r"Valid till:\s*(.+)$", text, re.MULTILINE)[1].strip())  # type: ignore[index]
            gst = re.search(r"(?:GST @ |GST |\+ GST )(\d+)%", text)
            gst_extra = int(gst[1]) if gst else None
            fr = re.search(r"(?:extra|freight)\s+(.+?)\s+per trip.*?(?:takes|capacity)\s+([\d.]+)\s*kg", text)
            freight = (parse_inr(fr[1]), float(fr[2])) if fr else None
            lead = int(re.search(r"(\d+) days (?:from PO|of order)", text)[1])  # type: ignore[index]
            lines = []
            for m in re.finditer(
                r"^\d+\)\s*(?:Sr\.?\s*|\(enq #|Item )(\d+)\)?\s*-\s*.+?\s:\s(.+?)\s+per (pc|piece|nos|dozen|bundle of (\d+)|kg)\b",
                text,
                re.MULTILINE,
            ):
                sr = int(m[1])
                item_name, kg = by_sr[sr]
                kind = m[3]
                unit = "pc" if kind in ("pc", "piece", "nos") else "dozen" if kind == "dozen" else "kg" if kind == "kg" else "bundle"
                pack = 12 if unit == "dozen" else int(m[4]) if unit == "bundle" else 1
                rest = text[m.end() :].split("\n", 2)
                moq = 0
                nxt = rest[1] if len(rest) > 1 else ""
                mm = re.match(r"\s+(?:MOQ|Min order|minimum|min order)\s+(\d+)\s*(pcs|dozen|bundles|kg)", nxt)
                if mm:
                    n = int(mm[1])
                    moq = {"pcs": n, "dozen": n * 12, "bundles": n * pack, "kg": math.ceil(dec(n) / dec(kg)) if mm[2] == "kg" else 0}[mm[2]]
                st = re.search(rf"Sr\.{sr} only (\d+) pcs (?:in stock, no further supply|ready stock, balance in (\d+) days)", text)
                stock = (int(st[1]), int(st[2]) if st[2] else None) if st else None
                lines.append(
                    {"item": (item_name, None, kg), "unit": unit, "pack": pack, "price": parse_inr(m[2]), "moq": moq, "stock": stock}
                )
            quotes.append((vendor, valid_till, gst_extra, freight, lead, lines))

        options, freight_terms = self._options(quotes, needs, order_date, need_by)
        feasible = {i: o for i, o in options.items() if o}
        total, combo = best_assignments(feasible, freight_terms)[0] if feasible else (0.0, ())
        choices = {item: "none" for item in needs}
        choices.update(dict(zip(sorted(feasible), combo, strict=True)))
        return {"choices": dict(sorted(choices.items())), "total_landed_cost": total}

    # ------------------------------------------------------------------ grade
    @safe_grade
    def grade(self, answer: Any, truth: dict[str, Any]) -> Grade:
        ans = as_dict(answer, "answer")
        got = as_dict(ans.get("choices"), "choices")
        if "total_landed_cost" not in ans:
            raise GradeError("missing `total_landed_cost`")
        norm = {_norm(k): v for k, v in got.items()}
        checks: list[Check] = []
        for item, vendor in truth["choices"].items():
            value = norm.get(_norm(item))
            checks.append(equal_check(f"choice:{item}", _norm(value) if isinstance(value, str) else value, _norm(vendor)))
        checks.append(money_check("total_landed_cost", ans["total_landed_cost"], truth["total_landed_cost"]))
        return Grade(tuple(checks))


def _norm(text: str) -> str:
    return " ".join(text.lower().split())


POLICY = """# Purchase policy: choosing vendors (Meridian Event Services)

1. **One vendor per item.** Each item is bought entirely from one vendor. Never split an item.
2. **Expired quotes are void.** Ignore any quotation whose "valid till" date is before the PO date.
   A quote valid until the PO date itself is still usable.
3. **Quantity actually bought.** Start from the required quantity. If the vendor has a minimum order
   quantity (MOQ) above it, you must buy the MOQ. Items priced per dozen or per bundle are sold in whole
   packs only, so round the pieces up to a whole number of packs. An MOQ in kg is converted to pieces
   with the item's weight per piece, rounding up. Pay for everything you buy, even the excess.
4. **Price basis.** Per-kg prices are charged on (pieces bought x weight per piece). Prices marked
   GST extra / exclusive: add GST on the material value of that item (each amount rounded to paise).
   GST-inclusive prices are used as they are.
5. **Freight.** "FOR site" means freight is included. Ex-works quotes charge the quoted amount per truck
   trip; trips = total weight bought from that vendor (all items together) divided by the truck capacity,
   rounded **up**. Freight amounts are GST-inclusive as quoted and are charged once per vendor actually used.
   Use the weights in `requirement.md`.
6. **Delivery.** Material arrives (PO date + lead time in days). It must arrive on or before the
   "must reach site by" date. If a vendor's ready stock is less than the quantity you would buy, the item
   can only be supplied when the stated balance arrives (that many days from PO); if no balance is
   offered, that vendor cannot supply the item.
7. **Objective.** Minimise the total landed cost (material incl. GST + freight) over all items together.
   Every item that some vendor can deliver in time must be bought. If no valid vendor can deliver an
   item in time, record that item as `"none"`; it adds nothing to the total.
"""

PROMPT = """# Task: choose suppliers for the site requirement

`requirement.md` lists what the site needs and by when. Vendors' replies are in `quotes/`.
Apply `purchase_policy.md` and pick the vendor for each item that gives the lowest **total**
landed cost (material incl. GST + freight, freight charged per vendor on combined weight).

Write `answer.json` in this exact shape:

```json
{
  "choices": {
    "Aluminium pipe 3m": "Shree Ganga Traders",
    "Ratchet strap 5m": "none"
  },
  "total_landed_cost": 184520.5
}
```

Use item names exactly as in `requirement.md`, and vendor names exactly as on the quote's
`From:` line (without the city). Use `"none"` for an item no valid vendor can deliver in time.
`total_landed_cost` is in rupees; it is graded to within ₹1.
"""
