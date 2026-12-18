"""Booking decision on a new event enquiry.

A client sends a WhatsApp enquiry for tents, chairs and coolers. Before replying,
the operations head must check the message is complete and consistent, that
stock is free over the dispatch-to-return window (net of confirmed bookings,
with partner sub-renting allowed up to a cap), that crew is available on setup
and teardown days, that the venue is within range, and that the client's budget
clears the minimum margin. The output is one decision with reasons, a quote and
the sub-rent plan, all fixed by the written policy.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import math
import random
import re
from typing import Any

from opsbench.core import Check, Family, Grade, GradeError, as_dict, equal_check, money_check, safe_grade, set_check, to_number
from opsbench.fmt import parse_date, parse_inr, render_date, render_inr
from opsbench.names import EVENT_KINDS, VENUES, firm, person, unique

GODOWN = "Indore"
ITEM_IDS = ("dome_sqft", "chairs", "coolers", "tables")
ITEM_INFO = {
    # description, unit, owned range, client rate, own cost, partner rate (per unit per day)
    "dome_sqft": ("Dome tent", "sq ft", (12000, 24000, 500), (6, 8), (2, 3), (4, 5)),
    "chairs": ("Folding chair", "pcs", (800, 2000, 50), (12, 18), (3, 5), (8, 11)),
    "coolers": ("Air cooler 75L", "pcs", (40, 90, 5), (450, 650), (120, 180), (300, 400)),
    "tables": ("Round table 5ft", "pcs", (60, 150, 10), (90, 140), (20, 35), (60, 80)),
}
CREW_DIVISORS = {"dome_sqft": 2000, "chairs": 300, "coolers": 15, "tables": 50}
EVENT_DAY_CREW = 2
DISTANCES = (
    ("Indore", 15), ("Dewas", 38), ("Ujjain", 56), ("Ratlam", 140), ("Bhopal", 195),
    ("Kota", 330), ("Vadodara", 350), ("Ahmedabad", 395), ("Nagpur", 445), ("Jaipur", 520),
)  # fmt: skip
BANDS = ((50, 5000, 7000), (150, 11000, 15000), (300, 22000, 28000), (None, 38000, 48000))
REASONS = (
    "missing_info",
    "contradictory_info",
    "too_far",
    "stock_conflict",
    "crew_shortage",
    "below_margin",
    "advance_short",
    "partner_sub_rent",
)

DATE_TOKEN = re.compile(
    r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{4}\b|\b\d{1,2}\.\d{1,2}\.\d{2}\b|\b\d{1,2}-[A-Z][a-z]{2}-\d{2}\b|\b\d{1,2}(?:st|nd|rd|th) [A-Z][a-z]{2} \d{4}\b"
)
ITEM_QTY = {
    "dome_sqft": re.compile(r"([\d,]+)\s*(?:sq ft|sqft|square feet)"),
    "chairs": re.compile(r"(\d+)\s*(?:chairs|kursiyan)\b|kursi\s+(\d+)"),
    "coolers": re.compile(r"(\d+)\s*(?:desert\s+)?coolers\b|cooler\s+(\d+)\s*nos"),
    "tables": re.compile(r"(\d+)\s*round tables\b|round table\s+(\d+)\s*nos"),
}
ITEM_MENTION = {"dome_sqft": "dome", "chairs": r"chair|kursi", "coolers": "cooler", "tables": "table"}


def window_days(start: dt.date, end: dt.date) -> list[dt.date]:
    return [start - dt.timedelta(days=1) + dt.timedelta(days=k) for k in range((end - start).days + 3)]


def reserved_by_day(bookings: list[dict[str, Any]], item: str, days: list[dt.date]) -> dict[dt.date, int]:
    out = {d: 0 for d in days}
    for b in bookings:
        if b["item"] != item or b["status"] != "confirmed":
            continue
        lo, hi = b["from"] - dt.timedelta(days=1), b["to"] + dt.timedelta(days=1)
        for d in days:
            if lo <= d <= hi:
                out[d] += b["qty"]
    return out


def crew_needed(requested: dict[str, int]) -> int:
    return sum(math.ceil(q / CREW_DIVISORS[i]) for i, q in requested.items())


def band_for(distance: int, bands: list[tuple[int | None, int, int]]) -> tuple[int, int]:
    for limit, cost, charge in bands:
        if limit is None or distance <= limit:
            return cost, charge
    raise ValueError("no band")


def decide(f: dict[str, Any]) -> dict[str, Any]:
    """The policy as a pure function of the facts. Shared by generator and reference solver."""
    if f["escalate"]:
        return {"decision": "escalate", "reasons": sorted(f["escalate"]), "quote_total": None, "sub_rent": {}}
    hard: set[str] = set()
    if f["distance"] > f["max_km"]:
        hard.add("too_far")
    start, end = f["start"], f["end"]
    days = window_days(start, end)
    sub: dict[str, int] = {}
    for item, req in sorted(f["requested"].items()):
        peak = max(reserved_by_day(f["bookings"], item, days).values())
        available = max(0, f["owned"][item] - peak)
        short = max(0, req - available)
        if short > req * f["cap"] // 100:
            hard.add("stock_conflict")
        elif short > 0:
            sub[item] = short
    setup_crew = crew_needed(f["requested"])
    for d in days:
        need = setup_crew if d in (days[0], days[-1]) else EVENT_DAY_CREW
        if f["crew"].get(d, 0) < need:
            hard.add("crew_shortage")
    if hard:
        return {"decision": "decline", "reasons": sorted(hard), "quote_total": None, "sub_rent": {}}

    n_days = (end - start).days + 1
    cost_band, charge_band = band_for(f["distance"], f["bands"])
    cost = cost_band + (2 * setup_crew + EVENT_DAY_CREW * n_days) * f["crew_rate"]
    standard = charge_band
    for item, req in f["requested"].items():
        r = f["rates"][item]
        s = sub.get(item, 0)
        cost += n_days * ((req - s) * r["own"] + s * r["partner"])
        standard += n_days * req * r["client"]
    p_min = -(-cost * (100 + f["margin"]) // 10000) * 100
    target = max(standard, p_min)
    soft: set[str] = set()
    if f["budget"] < p_min:
        soft.add("below_margin")
    if f["advance"] is not None and f["advance"] < f["advance_req"]:
        soft.add("advance_short")
    quote = p_min if "below_margin" in soft else min(f["budget"], target)
    reasons = soft | ({"partner_sub_rent"} if sub else set())
    return {"decision": "counter" if soft else "accept", "reasons": sorted(reasons), "quote_total": quote, "sub_rent": sub}


class BookingDecision(Family):
    id = "booking_decision"
    title = "Accept, counter, decline or escalate an event enquiry"
    category = "operations decision"
    summary = "Check a WhatsApp enquiry against stock, bookings, crew, distance and margin policy; decide and quote."

    # ------------------------------------------------------------------ generate
    def generate(self, rng: random.Random, difficulty: int) -> tuple[str, dict[str, str], dict[str, Any]]:
        max_km = rng.choice([250, 300, 350, 400])
        margin = rng.choice([15, 18, 20, 25, 30])
        advance_req = rng.choice([30, 40, 50])
        cap = rng.choice([10, 15, 20, 25])
        crew_rate = rng.choice([700, 800, 900, 1000])
        distances = [(c, max(5, round(km * rng.uniform(0.94, 1.06)))) for c, km in DISTANCES]
        bands = [(limit, cost + rng.choice([-1000, 0, 1000]), charge + rng.choice([0, 1000, 2000])) for limit, cost, charge in BANDS]
        rates = {}
        owned = {}
        for item in ITEM_IDS:
            _, _, (lo, hi, step), client, own, partner = ITEM_INFO[item]
            owned[item] = rng.randrange(lo, hi + 1, step)
            rates[item] = {"client": rng.randint(*client), "own": rng.randint(*own), "partner": rng.randint(*partner)}

        enquiry_date = dt.date(2027, 1, 10) + dt.timedelta(days=rng.randrange(300))
        start = enquiry_date + dt.timedelta(days=rng.randint(12, 30))
        n_days = rng.randint(1, 2 if difficulty == 1 else 3)
        end = start + dt.timedelta(days=n_days - 1)
        days = window_days(start, end)

        # Knobs bias the instance towards each outcome; the truth is always recomputed by `decide`.
        far = rng.random() < 0.15
        city, distance = rng.choice([d for d in distances if (d[1] > max_km) == far])
        items = ["dome_sqft", "chairs", "coolers"] + (["tables"] if difficulty >= 2 and rng.random() < 0.5 else [])
        requested = {}
        for item in items:
            frac = rng.uniform(0.25, 0.6)
            step = {"dome_sqft": 100, "chairs": 50, "coolers": 1, "tables": 5}[item]
            requested[item] = max(step, int(owned[item] * frac) // step * step)

        bookings: list[dict[str, Any]] = []
        clients = unique(rng, firm, 16)
        n_book = {1: 3, 2: 6, 3: 9}[difficulty]
        for k in range(n_book):
            item = rng.choice(items)
            b_start = start + dt.timedelta(days=rng.randint(-8, 8))
            b_end = b_start + dt.timedelta(days=rng.randint(0, 2))
            qty = max(1, int(owned[item] * rng.uniform(0.1, 0.3)))
            status = "cancelled" if difficulty >= 2 and rng.random() < 0.2 else "confirmed"
            bookings.append({"client": clients[k], "item": item, "qty": qty, "from": b_start, "to": b_end, "status": status})

        stock_knob = rng.choices(["none", "sub", "conflict"], weights=[5, 3 if difficulty >= 2 else 1, 2 if difficulty >= 2 else 1])[0]
        if stock_knob != "none":
            item = rng.choice(items)
            req = requested[item]
            cap_max = req * cap // 100
            sub_ok = stock_knob == "sub" and cap_max >= 1
            short = rng.randint(1, cap_max) if sub_ok else cap_max + rng.randint(1, max(1, req // 5))
            target_peak = owned[item] - max(0, req - short)
            if rng.random() < 0.4:  # a booking that ends two days before: its return day is our setup day
                b_from, b_to = start - dt.timedelta(days=rng.randint(3, 4)), start - dt.timedelta(days=2)
            else:
                b_from, b_to = start, end
            covered = [d for d in days if b_from - dt.timedelta(days=1) <= d <= b_to + dt.timedelta(days=1)]
            current = reserved_by_day(bookings, item, days)
            add = target_peak - max(current[d] for d in covered)
            if add > 0:
                bookings.append({"client": clients[n_book], "item": item, "qty": add, "from": b_from, "to": b_to, "status": "confirmed"})

        setup_crew = crew_needed(requested)
        crew = {}
        for k in range(-7, (end - start).days + 8):
            d = start + dt.timedelta(days=k)
            if d in (days[0], days[-1]):
                crew[d] = rng.randint(setup_crew, setup_crew + 5)
            elif d in days:
                crew[d] = rng.randint(EVENT_DAY_CREW, 8)
            else:
                crew[d] = rng.randint(0, 14)
        if difficulty >= 2 and rng.random() < 0.2:
            d = rng.choice(days)
            need = setup_crew if d in (days[0], days[-1]) else EVENT_DAY_CREW
            crew[d] = max(0, need - rng.randint(1, 3))

        advance = None
        if difficulty >= 2 and rng.random() < 0.5:
            advance = rng.choice([20, 25, 30, 40, 50])

        escalate: set[str] = set()
        esc_kind = None
        if rng.random() < {1: 0.15, 2: 0.2, 3: 0.25}[difficulty]:
            esc_kind = rng.choice(["city", "dates", "qty", "budget"] + (["bad_date", "outside_date"] if difficulty >= 2 else []))
            escalate.add("contradictory_info" if esc_kind in ("bad_date", "outside_date") else "missing_info")

        facts = {
            "escalate": set(),
            "distance": distance,
            "max_km": max_km,
            "start": start,
            "end": end,
            "requested": requested,
            "owned": owned,
            "bookings": bookings,
            "cap": cap,
            "crew": crew,
            "crew_rate": crew_rate,
            "bands": bands,
            "rates": {i: rates[i] for i in requested},
            "margin": margin,
            "advance": advance,
            "advance_req": advance_req,
            "budget": 0,
        }
        # Price the job once with a huge budget to learn p_min and the target, then place the budget.
        probe = decide({**facts, "budget": 10**12, "advance": None})
        if probe["decision"] == "accept":
            target = probe["quote_total"]
            facts_min = decide({**facts, "budget": 0, "advance": None})
            p_min = facts_min["quote_total"]
            where = rng.choices(["below", "between", "above"], weights=[3, 2, 3])[0]
            if where == "below":
                budget = int(p_min * rng.uniform(0.75, 0.96)) // 1000 * 1000
            elif where == "between" and target > p_min + 1000:
                budget = rng.randrange(p_min, target, 500) // 1000 * 1000 + 1000
            else:
                budget = -(-int(target * rng.uniform(1.0, 1.15)) // 1000) * 1000
        else:
            budget = rng.randrange(150, 900) * 1000
        facts["budget"] = budget
        facts["escalate"] = escalate
        truth = decide(facts)

        files = {
            "enquiry.txt": self._render_enquiry(rng, difficulty, facts, city, esc_kind, enquiry_date),
            "inventory.csv": self._render_inventory(owned),
            "bookings.csv": self._render_bookings(rng, difficulty, bookings),
            "crew.csv": "date,crew_free\n" + "".join(f"{d.isoformat()},{n}\n" for d, n in sorted(crew.items())),
            "cost_sheet.md": self._render_costs(rates, bands, distances, crew_rate),
            "policy.md": POLICY.format(max_km=max_km, margin=margin, advance=advance_req, cap=cap, crew_day=EVENT_DAY_CREW),
        }
        return PROMPT, dict(sorted(files.items())), truth

    # ------------------------------------------------------------------ render
    @staticmethod
    def _render_enquiry(rng: random.Random, difficulty: int, f: dict[str, Any], city: str, esc: str | None, when: dt.date) -> str:
        who = person(rng)
        org = firm(rng, trade=rng.choice(["Enterprises", "Agencies", "Traders"]))
        venue = rng.choice(VENUES)
        start, end = f["start"], f["end"]
        msgs: list[str] = []
        msgs.append(
            f"Namaste sir, {who} here from {org}. {rng.choice(EVENT_KINDS)} hai, approx {rng.choice([300, 500, 800, 1200])} guests. Tent aur cooling ka arrangement chahiye."
        )
        if esc == "city":
            msgs.append(f"Venue {venue} hai, location pin baad me bhejta hu.")
        else:
            msgs.append(
                rng.choice([f"Venue: {venue}, {city}", f"Function {city} me hai, {venue} pe.", f"{venue} ({city}) book ho gaya hai."])
            )

        def day(d: dt.date) -> str:
            return render_date(d, rng)

        if esc == "dates":
            msgs.append("Dates abhi final nahi hui, family se confirm karke bataunga. Next month hi hoga.")
        else:
            d1, d2 = day(start), day(end)
            if esc == "bad_date":
                month = rng.choice([2, 4, 6, 9, 11])
                bad_day = 30 if month == 2 else 31
                bad = rng.choice(
                    [
                        f"{bad_day:02d}/{month:02d}/{start.year}",
                        f"{bad_day}th {dt.date(2000, month, 1).strftime('%b')} {start.year}",
                        f"{bad_day:02d}.{month:02d}.{start.year % 100:02d}",
                    ]
                )
                if start == end or rng.random() < 0.5:
                    d1 = bad
                else:
                    d2 = bad
            if start == end and esc != "bad_date":
                msgs.append(rng.choice([f"Event date {d1}", f"Function {d1} ko hai."]))
            elif start == end:
                msgs.append(f"Function {d1} ko hai.")
            else:
                msgs.append(rng.choice([f"Dates: {d1} to {d2}", f"{d1} se {d2} tak program hai."]))

        phrases = {
            "dome_sqft": [
                f"dome tent approx {f['requested']['dome_sqft']:,} sq ft",
                f"{f['requested']['dome_sqft']} sqft ka dome",
                f"dome {f['requested']['dome_sqft']} square feet",
            ],
            "chairs": [f"{f['requested']['chairs']} chairs", f"kursi {f['requested']['chairs']}", f"{f['requested']['chairs']} kursiyan"],
            "coolers": [
                f"{f['requested']['coolers']} coolers",
                f"cooler {f['requested']['coolers']} nos",
                f"{f['requested']['coolers']} desert coolers",
            ],
        }
        if "tables" in f["requested"]:
            phrases["tables"] = [f"{f['requested']['tables']} round tables", f"round table {f['requested']['tables']} nos"]
        missing_phrase = {
            "dome_sqft": "dome bhi lagega, size site dekh ke batayenge",
            "chairs": "chairs bhi chahiye, count baad me confirm karunga",
            "coolers": "coolers bhi lagenge, kitne woh confirm karenge",
            "tables": "round tables bhi chahiye, count pending hai",
        }
        missing_item = rng.choice(sorted(phrases)) if esc == "qty" else None
        parts = [missing_phrase[i] if i == missing_item else rng.choice(phrases[i]) for i in sorted(phrases)]
        rng.shuffle(parts)
        msgs.append("Requirement: " + ", ".join(parts) + ".")

        if esc == "budget":
            msgs.append("Budget ka koi idea nahi hai abhi, aap hi rate bhej do.")
        else:
            amount = render_inr(f["budget"], rng)
            msgs.append(
                rng.choice(
                    [
                        f"Budget {amount} tak hai, usme ho jaye to best.",
                        f"Hamara budget around {amount} hai.",
                        f"Total budget max {amount}.",
                    ]
                )
            )
        if f["advance"] is not None:
            msgs.append(
                rng.choice([f"Advance {f['advance']}% de denge, baaki event ke baad.", f"{f['advance']}% advance abhi kar sakte hain."])
            )
        if esc == "outside_date":
            out_day = end + dt.timedelta(days=rng.randint(2, 6)) if rng.random() < 0.5 else start - dt.timedelta(days=rng.randint(2, 6))
            msgs.append(f"Ek baat, invitation card pe {day(out_day)} print hua hai, wahi date hai.")
        elif esc is None and difficulty == 3 and start != end and rng.random() < 0.5:
            msgs.append(f"{day(end)} wala din main function hai, uss din sab perfect chahiye.")
        msgs.append(rng.choice(["Jaldi reply karna sir.", "Rate aur availability bata dijiye.", "Thank you."]))

        out = [f"WhatsApp chat with {who}", ""]
        minute = rng.randrange(9 * 60, 22 * 60)
        for text in msgs:
            minute += rng.randint(1, 6)
            h, m = divmod(minute % (24 * 60), 60)
            stamp = f"{when.strftime('%d/%m/%y')}, {(h - 1) % 12 + 1}:{m:02d} {'AM' if h < 12 else 'PM'}"
            out.append(f"[{stamp}] {who}: {text}")
        return "\n".join(out) + "\n"

    @staticmethod
    def _render_inventory(owned: dict[str, int]) -> str:
        lines = ["item,description,unit,owned_qty"]
        for item in ITEM_IDS:
            desc, unit = ITEM_INFO[item][:2]
            lines.append(f"{item},{desc},{unit},{owned[item]}")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _render_bookings(rng: random.Random, difficulty: int, bookings: list[dict[str, Any]]) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(["booking_id", "client", "item", "qty", "event_from", "event_to", "status"])
        rows = sorted(bookings, key=lambda b: (b["from"], b["to"], b["item"], b["client"]))
        for k, b in enumerate(rows, 1):
            fmt = (lambda d: d.isoformat()) if difficulty == 1 else (lambda d: render_date(d, rng))
            writer.writerow([f"BK-{400 + k}", b["client"], b["item"], b["qty"], fmt(b["from"]), fmt(b["to"]), b["status"]])
        return buf.getvalue()

    @staticmethod
    def _render_costs(rates, bands, distances, crew_rate) -> str:  # type: ignore[no-untyped-def]
        out = [
            "# Cost sheet (internal)",
            "",
            "## Item rates (per unit per event day)",
            "",
            "| item | unit | client rate | our cost (own stock) | partner sub-rent rate |",
            "|---|---|---|---|---|",
        ]
        for item in ITEM_IDS:
            r = rates[item]
            out.append(f"| {item} | {ITEM_INFO[item][1]} | {r['client']} | {r['own']} | {r['partner']} |")
        out += [
            "",
            f"## Transport (round trip from our {GODOWN} godown, per job)",
            "",
            "| distance km (up to) | our cost | charge to client |",
            "|---|---|---|",
        ]
        for limit, cost, charge in bands:
            out.append(f"| {limit if limit is not None else 'above'} | {cost} | {charge} |")
        out += ["", f"## Distances from {GODOWN} godown (km)", "", "| city | km |", "|---|---|"]
        out += [f"| {c} | {km} |" for c, km in distances]
        out += ["", "## Crew", "", f"Crew cost: {crew_rate} per crew-day.", ""]
        return "\n".join(out) + "\n"

    # ------------------------------------------------------------------ solve
    def solve(self, files: dict[str, str]) -> dict[str, Any]:
        policy = files["policy.md"]

        def num(pattern: str) -> int:
            m = re.search(pattern, policy)
            assert m, pattern
            return int(m[1])

        max_km = num(r"Maximum distance: \*\*(\d+) km")
        margin = num(r"Minimum margin: \*\*(\d+)%")
        advance_req = num(r"Required advance: \*\*(\d+)%")
        cap = num(r"up to \*\*(\d+)%\*\*")

        costs = files["cost_sheet.md"]
        rates: dict[str, dict[str, int]] = {}
        for m in re.finditer(r"^\| (\w+) \| [^|]+ \| (\d+) \| (\d+) \| (\d+) \|$", costs, re.MULTILINE):
            rates[m[1]] = {"client": int(m[2]), "own": int(m[3]), "partner": int(m[4])}
        bands = []
        for m in re.finditer(r"^\| (\d+|above) \| (\d+) \| (\d+) \|$", costs, re.MULTILINE):
            bands.append((None if m[1] == "above" else int(m[1]), int(m[2]), int(m[3])))
        distances = {m[1]: int(m[2]) for m in re.finditer(r"^\| ([A-Z][a-z]+) \| (\d+) \|$", costs, re.MULTILINE)}
        crew_rate = int(re.search(r"Crew cost: (\d+) per crew-day", costs)[1])  # type: ignore[index]

        owned = {row["item"]: int(row["owned_qty"]) for row in csv.DictReader(io.StringIO(files["inventory.csv"]))}
        bookings = [
            {
                "item": r["item"],
                "qty": int(r["qty"]),
                "from": parse_date(r["event_from"]),
                "to": parse_date(r["event_to"]),
                "status": r["status"].strip().lower(),
            }
            for r in csv.DictReader(io.StringIO(files["bookings.csv"]))
        ]
        crew = {dt.date.fromisoformat(r["date"]): int(r["crew_free"]) for r in csv.DictReader(io.StringIO(files["crew.csv"]))}

        bodies = [re.sub(r"^\[[^\]]*\]\s*[^:]+:\s*", "", line) for line in files["enquiry.txt"].splitlines() if line.startswith("[")]
        text = "\n".join(bodies)
        escalate: set[str] = set()

        found_cities = [c for c in distances if re.search(rf"\b{c}\b", text)]
        if len(found_cities) != 1:
            escalate.add("missing_info")

        start = end = None
        period_seen = False
        for body in bodies:
            tokens = DATE_TOKEN.findall(body)
            parsed = []
            for tok in tokens:
                try:
                    parsed.append(parse_date(tok))
                except ValueError:
                    escalate.add("contradictory_info")
            if not tokens:
                continue
            if not period_seen:
                period_seen = True
                if parsed and len(parsed) == len(tokens):
                    start, end = parsed[0], parsed[-1]
                    if end < start:
                        escalate.add("contradictory_info")
            elif start is not None and end is not None:
                if any(not (start <= d <= end) for d in parsed):
                    escalate.add("contradictory_info")
        if not period_seen:
            escalate.add("missing_info")

        requested: dict[str, int] = {}
        for item in ITEM_IDS:
            m = ITEM_QTY[item].search(text)
            if m:
                requested[item] = int((m[1] or m[2]).replace(",", ""))
            elif re.search(ITEM_MENTION[item], text, re.IGNORECASE):
                escalate.add("missing_info")

        budget = None
        amount = r"(₹[\d,]+(?:\.\d\d)?|Rs\. \d+(?:\.\d\d)?/-|INR [\d,]+\.\d\d|[\d.]+ lakh|\d+k|\d+(?:\.\d\d)?)"
        for body in bodies:
            m = re.search(r"budget\D{0,12}?" + amount, body, re.IGNORECASE)
            if m:
                budget = parse_inr(m[1])
                break
        if budget is None:
            escalate.add("missing_info")
        adv = re.search(r"[Aa]dvance (\d+)%|(\d+)% advance", text)
        advance = int(adv[1] or adv[2]) if adv else None

        facts = {
            "escalate": escalate,
            "distance": distances[found_cities[0]] if len(found_cities) == 1 else 0,
            "max_km": max_km,
            "start": start,
            "end": end,
            "requested": requested,
            "owned": owned,
            "bookings": bookings,
            "cap": cap,
            "crew": crew,
            "crew_rate": crew_rate,
            "bands": bands,
            "rates": rates,
            "margin": margin,
            "advance": advance,
            "advance_req": advance_req,
            "budget": budget,
        }
        return decide(facts)

    # ------------------------------------------------------------------ grade
    @safe_grade
    def grade(self, answer: Any, truth: dict[str, Any]) -> Grade:
        ans = as_dict(answer, "answer")
        for key in ("decision", "reasons", "quote_total", "sub_rent"):
            if key not in ans:
                raise GradeError(f"missing `{key}`")
        got_sub = ans["sub_rent"] if ans["sub_rent"] is not None else {}
        got_sub = as_dict(got_sub, "sub_rent")
        checks: list[Check] = [
            equal_check("decision", ans["decision"], truth["decision"], weight=2.0),
            set_check("reasons", ans["reasons"], truth["reasons"]),
        ]
        if truth["quote_total"] is None:
            checks.append(Check("quote_total", ans["quote_total"] is None, f"expected null, got {ans['quote_total']!r}"))
        else:
            checks.append(money_check("quote_total", ans["quote_total"], truth["quote_total"]))
        want_sub = truth["sub_rent"]
        nonzero = {k for k, v in got_sub.items() if to_number(v) != 0}
        keys = sorted(set(want_sub) | nonzero)
        if not keys:
            checks.append(Check("sub_rent", True, "no sub-renting"))
        for item in keys:
            got = to_number(got_sub.get(item, 0))
            want = want_sub.get(item, 0)
            checks.append(
                Check(f"sub_rent:{item}", got is not None and abs(got - want) < 1e-9, f"expected {want}, got {got_sub.get(item)!r}")
            )
        return Grade(tuple(checks))


POLICY = """# Booking policy (Meridian Event Services)

Work through these steps **in order**. Reason codes are given in `code` style.

## 1. Is the enquiry usable?
Required facts: the venue city, the event date(s), a number for **every** item the client asks for,
and the client's budget. The client's advance offer is optional (if not mentioned, assume the client
will pay our required advance).

* Any required fact missing: decision `escalate`, reason `missing_info`.
* The enquiry contradicts itself: a date that does not exist on the calendar, or an event date in a
  later message that falls outside the event period stated earlier: decision `escalate`, reason
  `contradictory_info`. (A later message that mentions a date **inside** the stated period is fine.)
* Message timestamps in `[...]` are when the message was sent, not event dates.
* If escalating: `quote_total` is null and `sub_rent` is empty; list every escalation reason that applies.

## 2. Hard limits (any one means `decline`)
* Maximum distance: **{max_km} km** from our godown (see `cost_sheet.md`). Farther: `too_far`.
* **Stock.** The job blocks stock from the day before the first event day (dispatch/setup) to the
  day after the last event day (teardown/return). Every **confirmed** booking in `bookings.csv`
  blocks its stock the same way (one day before its `event_from` to one day after its `event_to`);
  cancelled bookings block nothing. For each item, available = owned qty minus the largest total
  reserved on any single day of our window. Shortage = requested minus available (if positive).
* **Sub-renting:** we may hire a shortage from a partner, up to **{cap}%** of the requested quantity
  of that item (rounded down). A shortage above that limit is a `stock_conflict`.
* **Crew.** Setup crew = ceil(dome sq ft / 2000) + ceil(chairs / 300) + ceil(coolers / 15)
  + ceil(round tables / 50), counting only items requested. That many crew are needed on the setup
  day and on the teardown day, and {crew_day} crew on each event day. If `crew.csv` shows fewer free crew
  than needed on any of those days: `crew_shortage`.
* If declining: list every hard-limit reason that applies; `quote_total` is null and `sub_rent` is empty.

## 3. Price
Let D = number of event days (setup and teardown days are not charged).
* Our cost = D x sum over items of (own units x our cost + sub-rented units x partner rate)
  + our transport cost for the distance band + crew-days x crew cost, where
  crew-days = 2 x setup crew + {crew_day} x D.
* Minimum margin: **{margin}%** on cost. Minimum price = cost x (1 + margin), rounded **up** to the next ₹100.
* Standard price = D x sum over items of (requested units x client rate) + transport charge to client.
* Target price = the higher of standard price and minimum price.

## 4. Decide
* Required advance: **{advance}%**. If the client offers a lower advance: `advance_short`.
* If the budget is below the minimum price: `below_margin`.
* Either reason present: decision `counter`; otherwise `accept`.
* `quote_total`: the minimum price when `below_margin`; otherwise the lower of the client's budget and the target price.
* `sub_rent` lists the units hired from the partner per item (accept or counter). Whenever it is not
  empty, also add the reason `partner_sub_rent`.
"""

PROMPT = """# Task: decide on a new event enquiry

A client has sent the WhatsApp enquiry in `enquiry.txt`. Using `inventory.csv`, `bookings.csv`,
`crew.csv`, `cost_sheet.md` and `policy.md`, decide whether to accept, counter, decline or escalate,
exactly as `policy.md` prescribes.

Write `answer.json` in this exact shape:

```json
{
  "decision": "counter",
  "reasons": ["below_margin", "partner_sub_rent"],
  "quote_total": 412300,
  "sub_rent": {"chairs": 40}
}
```

* `decision`: one of `accept`, `counter`, `decline`, `escalate`.
* `reasons`: reason codes from `policy.md` (empty list if none).
* `quote_total`: rupees, or `null` when declining or escalating. Graded to within ₹1.
* `sub_rent`: units to hire from the partner, keyed by item id from `inventory.csv`
  (`dome_sqft`, `chairs`, `coolers`, `tables`); `{}` if none.
"""
