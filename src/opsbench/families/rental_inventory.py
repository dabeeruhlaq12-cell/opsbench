"""Rental inventory: reconcile event-rental stock across challans and a godown count.

Chairs, tables, coolers and carpets go out to events on delivery challans and
come back on return challans, often partially, sometimes with damaged pieces or
pieces the client has agreed to pay for. At higher difficulty stock is moved
straight from one event to another, a challan is cancelled after it was typed,
and the office keeps a duplicate copy of a challan. Items are written by code or
by whatever the godown boys call them. The agent must say what is still out at
each event, what the godown should hold, and what is missing without any
document to explain it.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import math
import random
import re
from typing import Any

from opsbench.core import Check, Family, Grade, GradeError, as_dict, safe_grade
from opsbench.fmt import render_date
from opsbench.names import EVENT_KINDS, FIRST_NAMES, SURNAMES, VENUES

BUYER = "Meridian Event Services Pvt. Ltd."

# code, master description, aliases used in challans, unit, opening range
CATALOG = (
    ("FC-01", "Folding chair (steel)", ("kursi", "folding chair", "F/chair"), "nos", (400, 900)),
    ("RT-05", "Round table 5ft", ("round table", "gol table", "R/table 5ft"), "nos", (60, 160)),
    ("BT-06", "Buffet table 6ft", ("buffet table", "lambi table"), "nos", (40, 120)),
    ("AC-75", "Air cooler 75L", ("cooler", "desert cooler"), "nos", (40, 110)),
    ("PF-24", "Pedestal fan 24in", ("pankha", "stand fan"), "nos", (50, 140)),
    ("CR-20", "Carpet roll 20ft", ("carpet", "dari roll"), "rolls", (60, 150)),
    ("SF-03", "Sofa set 3 seater", ("sofa", "sofa set"), "sets", (20, 60)),
    ("LP-54", "LED par light", ("par light", "LED par"), "nos", (60, 160)),
    ("SP-10", "Shamiana panel 10x10", ("shamiana", "kanat panel"), "nos", (80, 200)),
    ("GS-02", "Gas heater (patio)", ("heater", "gas heater"), "nos", (20, 50)),
)
SEPARATORS = (" - ", " ..... ", ": ", " -- ")


class RentalInventory(Family):
    id = "rental_inventory"
    title = "Event-rental stock reconciliation"
    category = "inventory"
    summary = "Reconcile dispatch and return challans against opening stock and a godown count: outstanding by event, expected stock, unexplained shortage."

    # ------------------------------------------------------------------ generate
    def generate(self, rng: random.Random, difficulty: int) -> tuple[str, dict[str, str], dict[str, Any]]:
        n_items = {1: 4, 2: 6, 3: 8}[difficulty]
        n_events = {1: 2, 2: 3, 3: 4}[difficulty]
        items = sorted(rng.sample(CATALOG, n_items), key=lambda c: c[0])
        codes = [c[0] for c in items]
        by_code = {c[0]: c for c in items}
        opening = {c[0]: rng.randint(*c[4]) for c in items}
        stock = dict(opening)

        start = dt.date(2027, rng.randint(1, 11), 1) + dt.timedelta(days=rng.randrange(5))
        count_date = start + dt.timedelta(days=24)

        surnames = rng.sample(SURNAMES, n_events)
        venues = rng.sample(VENUES, n_events)
        kinds = [rng.choice(EVENT_KINDS) for _ in range(n_events)]
        events = [{"name": f"{s} {k}", "venue": v} for s, k, v in zip(surnames, kinds, venues, strict=True)]

        # Documents are numbered after they are sorted by date, so numbers run in date order.
        docs: list[tuple[dt.date, int, str, int, str, str]] = []  # (date, order, kind, group, suffix, text)
        mark = "@@NO@@"

        held: dict[str, dict[str, int]] = {e["name"]: {} for e in events}
        dispatched_total = dict.fromkeys(codes, 0)

        # ---------------------------------------------------------- dispatches
        for ei, ev in enumerate(events):
            ev_items = rng.sample(codes, min(len(codes), rng.randint(2, 4 if difficulty > 1 else 3)))
            qtys = {}
            for code in sorted(ev_items):
                cap = stock[code] // (n_events - ei + 1)
                q = max(1, rng.randint(max(1, cap // 3), max(1, cap)))
                qtys[code] = q
                stock[code] -= q
                dispatched_total[code] += q
                held[ev["name"]][code] = q
            day = start + dt.timedelta(days=rng.randrange(0, 6))
            ev["dispatch_day"] = day
            if difficulty >= 2 and len(qtys) >= 2 and rng.random() < 0.5:
                keys = sorted(qtys)
                first_part = {k: qtys[k] for k in keys[: len(keys) // 2]}
                second_part = {k: qtys[k] for k in keys[len(keys) // 2 :]}
                parts = [first_part, second_part]
            else:
                parts = [qtys]
            for pi, part in enumerate(parts):
                d = day + dt.timedelta(days=pi)
                text = self._challan(rng, "DELIVERY CHALLAN", mark, d, ev, part, by_code, outgoing=True)
                group = len(docs)
                docs.append((d, len(docs), "DC", group, "", text))
                if difficulty >= 3 and pi == 0 and ei == 0:
                    copy = text.replace("DELIVERY CHALLAN", "DELIVERY CHALLAN (OFFICE COPY)", 1)
                    docs.append((d, len(docs), "DC", group, "_office_copy", copy))

        if difficulty >= 3:
            # A challan typed but cancelled: nothing left the godown.
            ev = rng.choice(events)
            code = rng.choice(codes)
            d = ev["dispatch_day"] + dt.timedelta(days=1)
            text = self._challan(rng, "DELIVERY CHALLAN", mark, d, ev, {code: rng.randint(5, 30)}, by_code, outgoing=True)
            text += "\n*** CANCELLED — gaadi nahi gayi, maal godown me hi hai. Is challan ko ignore karein. ***\n"
            docs.append((d, len(docs), "DC", len(docs), "", text))

        # ---------------------------------------------------------- site-to-site transfers
        transfers_in: dict[str, dict[str, int]] = {}
        if difficulty >= 2:
            n_tr = 1 if difficulty == 2 else 2
            for _ in range(n_tr):
                src, dst = rng.sample(events, 2)
                movable = sorted(c for c, q in held[src["name"]].items() if q >= 4)
                if not movable:
                    continue
                code = rng.choice(movable)
                q = rng.randint(1, held[src["name"]][code] // 2)
                held[src["name"]][code] -= q
                held[dst["name"]][code] = held[dst["name"]].get(code, 0) + q
                transfers_in.setdefault(dst["name"], {})[code] = transfers_in.get(dst["name"], {}).get(code, 0) + q
                d = max(src["dispatch_day"], dst["dispatch_day"]) + dt.timedelta(days=rng.randint(2, 4))
                text = self._transfer(rng, mark, d, src, dst, code, q, by_code)
                docs.append((d, len(docs), "ST", len(docs), "", text))

        # ---------------------------------------------------------- returns
        outstanding: dict[str, dict[str, int]] = {}
        returned_total = dict.fromkeys(codes, 0)
        damaged_total = dict.fromkeys(codes, 0)
        for ev in events:
            name = ev["name"]
            hold = {c: q for c, q in held[name].items() if q > 0}
            partial = rng.random() < {1: 0.5, 2: 0.6, 3: 0.7}[difficulty]
            ret_good: dict[str, int] = {}
            remarks: list[tuple[str, str, int]] = []  # (kind, code, qty) for losses
            damaged_wanted: dict[str, int] = {}
            out_now: dict[str, int] = {}
            for code in sorted(hold):
                q = hold[code]
                stays = 0
                if partial and rng.random() < 0.5:
                    stays = rng.randint(1, max(1, q // 3))
                lost_ack = 0
                if q - stays >= 6 and rng.random() < {1: 0.25, 2: 0.3, 3: 0.35}[difficulty]:
                    lost_ack = rng.randint(1, 3)
                lost_disputed = 0
                if difficulty >= 3 and q - stays - lost_ack >= 6 and rng.random() < 0.25:
                    lost_disputed = rng.randint(1, 2)
                back = q - stays - lost_ack - lost_disputed
                if back >= 4 and rng.random() < 0.35:
                    damaged_wanted[code] = rng.randint(1, min(4, back))
                ret_good[code] = back
                returned_total[code] += back
                if lost_ack:
                    remarks.append(("lost_ack", code, lost_ack))
                if lost_disputed:
                    remarks.append(("lost_disputed", code, lost_disputed))
                if stays + lost_disputed:
                    out_now[code] = stays + lost_disputed
            outstanding[name] = out_now
            ret_items = {c: q for c, q in ret_good.items() if q > 0}
            if not ret_items:
                continue
            # Split the return over one or two challans.
            chunks = [ret_items]
            if difficulty >= 2 and rng.random() < 0.5 and any(q >= 2 for q in ret_items.values()):
                first: dict[str, int] = {}
                second: dict[str, int] = {}
                for c, q in sorted(ret_items.items()):
                    if q >= 2 and rng.random() < 0.6:
                        k = rng.randint(1, q - 1)
                        first[c], second[c] = k, q - k
                    elif rng.random() < 0.5:
                        first[c] = q
                    else:
                        second[c] = q
                chunks = [ch for ch in (first, second) if ch]
            chunk_remarks: list[list[tuple[str, str, int]]] = [[] for _ in chunks]
            chunk_remarks[-1].extend(remarks)
            for code, dmg in sorted(damaged_wanted.items()):
                target = max(range(len(chunks)), key=lambda i, code=code: (chunks[i].get(code, 0), i))
                dmg = min(dmg, chunks[target][code])
                damaged_total[code] += dmg
                chunk_remarks[target].append(("damaged", code, dmg))
            last_day = ev["dispatch_day"] + dt.timedelta(days=rng.randint(7, 12))
            for k, chunk in enumerate(chunks):
                d = last_day + dt.timedelta(days=k * rng.randint(1, 3))
                rem = sorted(chunk_remarks[k], key=lambda r: (r[1], r[0]))
                rng.shuffle(rem)
                text = self._challan(rng, "RETURN CHALLAN / MAAL WAPSI", mark, d, ev, chunk, by_code, outgoing=False, remarks=rem)
                docs.append((d, len(docs), "RC", len(docs), "", text))

        expected = {c: opening[c] - dispatched_total[c] + returned_total[c] for c in codes}

        # ---------------------------------------------------------- physical count with unexplained loss
        shortage = dict.fromkeys(codes, 0)
        for code in rng.sample(codes, {1: 1, 2: rng.randint(1, 2), 3: rng.randint(2, 3)}[difficulty]):
            good_avail = expected[code] - damaged_total[code]
            if good_avail >= 3:
                shortage[code] = rng.randint(1, min(8, good_avail // 3))
        count_rows = []
        for code in codes:
            good = expected[code] - damaged_total[code] - shortage[code]
            count_rows.append(
                [code, by_code[code][1], good, damaged_total[code], "damaged kept in repair corner" if damaged_total[code] else ""]
            )

        files: dict[str, str] = {}
        next_no = {"DC": rng.randrange(1000, 1800), "RC": rng.randrange(200, 700), "ST": rng.randrange(10, 90)}
        folder = {"DC": "dispatch", "RC": "returns", "ST": "transfers"}
        assigned: dict[int, str] = {}
        for _, _, kind, group, suffix, text in sorted(docs, key=lambda x: (x[0], x[1])):
            if group not in assigned:
                assigned[group] = f"{kind}-{next_no[kind]:03d}"
                next_no[kind] += 1
            number = assigned[group]
            files[f"{folder[kind]}/{number}{suffix}.txt"] = text.replace(mark, number)
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(["item_code", "description", "also_called", "unit", "opening_qty"])
        for c in items:
            w.writerow([c[0], c[1], "; ".join(c[2]), c[3], opening[c[0]]])
        files["opening_stock.csv"] = buf.getvalue()
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(["item_code", "description", "counted_good", "counted_damaged", "remarks"])
        w.writerows(count_rows)
        files["physical_count.csv"] = (
            f"# Godown physical count taken on {render_date(count_date, rng)} by {rng.choice(FIRST_NAMES)}\n" + buf.getvalue()
        )
        files["stock_policy.md"] = POLICY

        truth = {
            "outstanding": {e["name"]: {c: q for c, q in sorted(outstanding[e["name"]].items()) if q} for e in events},
            "expected_on_hand": expected,
            "unexplained_shortage": shortage,
        }
        prompt = PROMPT.format(n_events=n_events, example_event=events[0]["name"], example_code=codes[0], example_code2=codes[1])
        return prompt, files, truth

    # ------------------------------------------------------------------ rendering helpers
    @staticmethod
    def _label(rng: random.Random, code: str, by_code: dict[str, tuple[Any, ...]]) -> str:
        c = by_code[code]
        style = rng.randrange(4)
        if style == 0:
            return f"{code} {c[1]}"
        if style == 1:
            return code
        alias = rng.choice(c[2])
        return alias.upper() if rng.random() < 0.2 else alias

    def _challan(
        self,
        rng: random.Random,
        title: str,
        number: str,
        day: dt.date,
        ev: dict[str, Any],
        qtys: dict[str, int],
        by_code: dict[str, tuple[Any, ...]],
        outgoing: bool,
        remarks: list[tuple[str, str, int]] | None = None,
    ) -> str:
        if outgoing:
            party = f"To: {ev['name']} @ {ev['venue']}"
        else:
            party = rng.choice([f"From: {ev['name']} ({ev['venue']})", f"From site: {ev['venue']}"])
        vehicle = f"MP{rng.randint(9, 13):02d} {rng.choice('ABCDGH')}{rng.choice('ABCDEFGHJKLMNPR')} {rng.randint(1000, 9999)}"
        out = [
            f"{BUYER}",
            f"{title}    No. {number}",
            f"Date: {render_date(day, rng)}",
            party,
            f"Vehicle: {vehicle}    Driver: {rng.choice(FIRST_NAMES)}",
            "-" * 48,
        ]
        keys = sorted(qtys)
        rng.shuffle(keys)
        for k, code in enumerate(keys, 1):
            unit = by_code[code][3]
            unit_txt = rng.choice([unit, unit, ""])
            label = self._label(rng, code, by_code)
            line = f"{k}. {label}{rng.choice(SEPARATORS)}{qtys[code]}" + (f" {unit_txt}" if unit_txt else "")
            out.append(line)
        out.append("-" * 48)
        if remarks:
            out.append("Remarks:")
            for kind, code, q in remarks:
                label = self._label(rng, code, by_code)
                if kind == "damaged":
                    out.append(
                        rng.choice(
                            [
                                f"- {q} {label} damaged (upar count me included, repair me rakhe)",
                                f"- {label}: {q} toota/damaged, counted above",
                            ]
                        )
                    )
                elif kind == "lost_ack":
                    out.append(
                        rng.choice([f"- {q} {label} missing, client will pay", f"- {label}: {q} kam aaye, client ne bola paise de denge"])
                    )
                else:
                    out.append(
                        rng.choice(
                            [
                                f"- {q} {label} kam aaye, client check karke batayega",
                                f"- {label}: {q} short, client disputes, not agreed yet",
                            ]
                        )
                    )
        out.append(rng.choice(["Receiver sign: ____", "Checked by godown: ____", "(sign)"]))
        return "\n".join(out) + "\n"

    def _transfer(
        self,
        rng: random.Random,
        number: str,
        day: dt.date,
        src: dict[str, Any],
        dst: dict[str, Any],
        code: str,
        q: int,
        by_code: dict[str, tuple[Any, ...]],
    ) -> str:
        label = self._label(rng, code, by_code)
        out = [
            BUYER,
            f"SITE TO SITE TRANSFER NOTE    No. {number}",
            f"Date: {render_date(day, rng)}",
            f"From site: {src['name']} ({src['venue']})",
            f"To site: {dst['name']} ({dst['venue']})",
            "-" * 48,
            f"1. {label}{rng.choice(SEPARATORS)}{q}",
            "-" * 48,
            rng.choice(["Maal seedha site se site gaya, godown nahi aaya.", "Direct transfer, not via godown."]),
        ]
        return "\n".join(out) + "\n"

    # ------------------------------------------------------------------ solve
    def solve(self, files: dict[str, str]) -> dict[str, Any]:
        opening: dict[str, int] = {}
        alias: dict[str, str] = {}
        for row in csv.DictReader(io.StringIO(files["opening_stock.csv"])):
            code = row["item_code"]
            opening[code] = int(row["opening_qty"])
            alias[code.lower()] = code
            alias[row["description"].lower()] = code
            for a in row["also_called"].split(";"):
                alias[a.strip().lower()] = code

        def to_code(label: str) -> str:
            label = label.strip()
            m = re.match(r"^([A-Z]{2}-\d{2})\b", label)
            if m and m[1] in opening:
                return m[1]
            return alias[label.lower()]

        line_re = re.compile(r"^\s*\d+\.\s+(.*\S)(?: - | \.+ |: | -- )(\d+)(?:\s+[a-z]+)?\s*$")

        def items_of(text: str) -> dict[str, int]:
            out: dict[str, int] = {}
            for line in text.splitlines():
                m = line_re.match(line)
                if m:
                    code = to_code(m[1])
                    out[code] = out.get(code, 0) + int(m[2])
            return out

        venue_to_event: dict[str, str] = {}
        dispatched: list[tuple[str, dict[str, int]]] = []
        seen_dc: set[str] = set()
        for path in sorted(p for p in files if p.startswith("dispatch/")):
            text = files[path]
            if "CANCELLED" in text:
                continue
            no = re.search(r"No\.\s*(DC-\d+)", text)[1]  # type: ignore[index]
            if no in seen_dc:
                continue
            seen_dc.add(no)
            m = re.search(r"^To: (.+) @ (.+)$", text, re.MULTILINE)
            assert m
            venue_to_event[m[2].strip()] = m[1].strip()
            dispatched.append((m[1].strip(), items_of(text)))

        events = sorted(set(venue_to_event.values()))
        out: dict[str, dict[str, int]] = {e: {} for e in events}
        on_hand = dict(opening)

        def add(ev: str, code: str, q: int) -> None:
            out[ev][code] = out[ev].get(code, 0) + q

        for ev, its in dispatched:
            for code, q in its.items():
                add(ev, code, q)
                on_hand[code] -= q

        for path in sorted(p for p in files if p.startswith("transfers/")):
            text = files[path]
            src = re.search(r"^From site: (.+) \(", text, re.MULTILINE)[1]  # type: ignore[index]
            dst = re.search(r"^To site: (.+) \(", text, re.MULTILINE)[1]  # type: ignore[index]
            for code, q in items_of(text).items():
                add(src, code, -q)
                add(dst, code, q)

        for path in sorted(p for p in files if p.startswith("returns/")):
            text = files[path]
            m = re.search(r"^From: (.+) \((.+)\)$", text, re.MULTILINE)
            ev = m[1].strip() if m else venue_to_event[re.search(r"^From site: (.+)$", text, re.MULTILINE)[1].strip()]  # type: ignore[index]
            for code, q in items_of(text).items():
                add(ev, code, -q)
                on_hand[code] += q
            for line in text.splitlines():
                if not line.startswith("- "):
                    continue
                if "client will pay" not in line and "paise de denge" not in line:
                    continue
                m1 = re.match(r"^- (\d+) (.+) missing, client will pay$", line)
                m2 = re.match(r"^- (.+): (\d+) kam aaye", line)
                if m1:
                    q, code = int(m1[1]), to_code(m1[2])
                else:
                    assert m2, line
                    q, code = int(m2[2]), to_code(m2[1])
                add(ev, code, -q)

        counted: dict[str, int] = {}
        count_text = "\n".join(line for line in files["physical_count.csv"].splitlines() if not line.startswith("#"))
        for row in csv.DictReader(io.StringIO(count_text)):
            counted[row["item_code"]] = int(row["counted_good"]) + int(row["counted_damaged"])

        return {
            "outstanding": {e: {c: q for c, q in sorted(v.items()) if q} for e, v in out.items()},
            "expected_on_hand": on_hand,
            "unexplained_shortage": {c: on_hand[c] - counted[c] for c in opening},
        }

    # ------------------------------------------------------------------ grade
    @safe_grade
    def grade(self, answer: Any, truth: dict[str, Any]) -> Grade:
        ans = as_dict(answer, "answer")
        checks: list[Check] = []

        def qty_map(value: Any) -> dict[str, int] | None:
            if not isinstance(value, dict):
                return None
            out = {}
            for k, v in value.items():
                if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v) or v != int(v):
                    raise GradeError(f"quantity for {k!r} must be a whole number")
                if int(v):
                    out[str(k)] = int(v)
            return out

        got_out = ans.get("outstanding")
        n_ev = len(truth["outstanding"])
        for ev, want in truth["outstanding"].items():
            got = qty_map(got_out.get(ev, {})) if isinstance(got_out, dict) else None
            checks.append(Check(f"outstanding:{ev}", got == want, f"expected {want}, got {got}", weight=1.0 / n_ev))
        if isinstance(got_out, dict):
            extra = sorted(set(got_out) - set(truth["outstanding"]))
            if extra:
                raise GradeError(f"answer names events that do not exist: {extra}")

        for field in ("expected_on_hand", "unexplained_shortage"):
            raw = ans.get(field)
            got = None
            if isinstance(raw, dict):
                got = {}
                for k, v in raw.items():
                    if isinstance(v, bool) or not isinstance(v, int | float):
                        raise GradeError(f"{field}[{k!r}] must be a number")
                    got[str(k)] = v
            n = len(truth[field])
            for code, want in truth[field].items():
                if got is None:
                    val = None
                elif field == "unexplained_shortage":
                    val = got.get(code, 0)
                else:
                    val = got.get(code)
                checks.append(Check(f"{field}:{code}", val is not None and val == want, f"expected {want}, got {val!r}", weight=1.0 / n))
        return Grade(tuple(checks))


POLICY = """# Godown stock policy (Meridian Event Services)

All quantities are whole units. Item codes are in `opening_stock.csv`; challans may write an item by its code,
its description or any name in the `also_called` column.

**Documents**

- `dispatch/DC-*.txt` — delivery challans: stock leaves the godown for an event.
  A challan marked CANCELLED never left the godown. An office copy repeats a challan already on file
  (same challan number) and must be counted only once.
- `transfers/ST-*.txt` — stock moved directly from one event site to another. It never passes through the godown.
- `returns/RC-*.txt` — return challans: stock comes back to the godown from an event. A return challan may name the
  event or only its venue. The quantity on each item line is everything physically received, **including** any damaged
  pieces mentioned in the remarks.

**Definitions**

- **Outstanding at an event** = dispatched to it + transferred in − transferred out − returned − pieces the client has
  agreed to pay for (remarks like "client will pay" / "paise de denge"; these are written off).
  Pieces reported short that the client has **not** agreed to pay for are still outstanding at the event.
- **Expected on hand** (per item) = opening qty − total dispatched + total returned. Damaged pieces that came back
  are in the godown (kept in the repair corner) and count as on hand. Written-off pieces are not on hand.
- **Unexplained shortage** (per item) = expected on hand − (counted good + counted damaged) from `physical_count.csv`.
"""

PROMPT = """# Task: rental stock reconciliation

You run the godown for Meridian Event Services. Stock went out to {n_events} events this period. Reconcile it using
`opening_stock.csv`, the challans in `dispatch/`, `returns/` and (if present) `transfers/`, and the godown's
`physical_count.csv`, following `stock_policy.md`.

Write `answer.json` in this exact shape:

```json
{{
  "outstanding": {{
    "{example_event}": {{"{example_code}": 12, "{example_code2}": 3}}
  }},
  "expected_on_hand": {{"{example_code}": 410, "{example_code2}": 95}},
  "unexplained_shortage": {{"{example_code}": 2, "{example_code2}": 0}}
}}
```

- `outstanding`: one entry for **every** event (as named on its delivery challan); inside it, item codes still out at
  that event with their quantities (leave out items with nothing outstanding; an event with nothing out is `{{}}`).
- `expected_on_hand`: every item code in `opening_stock.csv`.
- `unexplained_shortage`: every item code in `opening_stock.csv` (0 if nothing is missing).

Use item codes (like `{example_code}`), not descriptions. Quantities are whole numbers.
"""
