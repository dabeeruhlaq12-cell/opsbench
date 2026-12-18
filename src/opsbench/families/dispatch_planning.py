"""Dispatch planning: load tomorrow's events onto the fewest-rupee set of truck trips.

The dispatch desk at an event-rental company gets a WhatsApp list of jobs, each
with the items that must reach a venue. Item weights are kept in mixed units
(per piece, per bundle of ten, per coil, in grams or tonnes), the fleet sheet
prices each trip by route band, and later messages in the group add items,
postpone a job or pull a truck into the workshop. The agent must build a
feasible plan (one truck per load, shared trips only on the same route, weight
and dome-frame limits, fleet counts) at minimum cost. The reference optimum is
exact: every set partition of every route's jobs is enumerated and the routes
are combined by dynamic programming over truck usage.
"""

from __future__ import annotations

import csv
import io
import itertools
import math
import random
import re
from typing import Any

from opsbench.core import Check, Family, Grade, GradeError, as_dict, money_check, safe_grade
from opsbench.fmt import parse_inr, render_date, render_inr
from opsbench.names import EVENT_KINDS, VENUES, person

COMPANY = "Meridian Event Services Pvt. Ltd."

# code, name, aliases used on WhatsApp, requirement unit, pack size (in requirement units), pack label, grams per pack
ITEMS: tuple[tuple[str, str, tuple[str, str], str, int, str, int], ...] = (
    ("FC", "Folding chair (steel)", ("kursi", "chair"), "pcs", 10, "bundle of 10", 38_000),
    ("RT", "Round table 5ft", ("gol table", "round table"), "pcs", 1, "piece", 22_000),
    ("AC", "Air cooler 75L", ("cooler", "air cooler"), "pcs", 1, "piece", 28_000),
    ("TA", "Tower AC 2 ton", ("tower AC", "standing AC"), "pcs", 1, "piece", 85_000),
    ("LP", "LED par light", ("par light", "LED par"), "pcs", 1, "piece", 2_400),
    ("CB", "Copper cable 4 sqmm", ("cable", "taar"), "m", 100, "coil of 100 m", 18_000),
    ("SH", "Shamiana cloth", ("shamiana", "kapda"), "sqft", 100, "per 100 sqft", 9_000),
    ("CR", "Carpet roll 12x30 ft", ("carpet", "dari"), "pcs", 1, "roll", 35_000),
    ("TR", "Aluminium truss 2m", ("truss", "truss piece"), "pcs", 1, "piece", 14_000),
    ("DG", "Silent DG set 25 kVA", ("genset", "DG set"), "pcs", 1, "piece", 650_000),
    ("DF", "Dome frame set 10m span", ("dome frame", "dome ka frame"), "pcs", 1, "set", 450_000),
)
ITEM_BY_CODE = {it[0]: it for it in ITEMS}

# quantity choices in requirement units (difficulty 1 uses whole packs only)
QTY = {
    "FC": tuple(range(50, 310, 10)),
    "RT": tuple(range(5, 31)),
    "AC": tuple(range(4, 21)),
    "TA": tuple(range(1, 7)),
    "LP": tuple(range(6, 41, 2)),
    "CB": tuple(range(100, 501, 100)),
    "SH": tuple(range(300, 2001, 100)),
    "CR": tuple(range(2, 13)),
    "TR": tuple(range(4, 25, 2)),
    "DG": (1,),
    "DF": (1, 1, 2),
}
MESSY_QTY = {
    "FC": tuple(range(55, 300, 10)),
    "CB": tuple(range(50, 451, 50)),
    "SH": tuple(range(350, 1951, 100)),
}

# name, own/hired, capacity kg, dome-frame slots, availability range, base cost per band
TRUCKS = (
    ("Tata Ace", "own", 750, 0, (1, 2), {"A": 700, "B": 1100, "C": 1600}),
    ("Tata 407", "own", 2500, 1, (1, 2), {"A": 1500, "B": 2300, "C": 3400}),
    ("Eicher 14 ft", "own", 4000, 2, (1, 1), {"A": 2400, "B": 3500, "C": 5000}),
    ("Eicher 17 ft (hired)", "hired", 6000, 3, (1, 2), {"A": 4200, "B": 6000, "C": 8500}),
)

ROUTES = (
    ("R1", "City (within Ujjain limits)", "A"),
    ("R2", "Dewas Road", "B"),
    ("R3", "Indore Road", "B"),
    ("R4", "Nagda - Khachrod side", "C"),
)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower().replace("(hired)", ""))


class DispatchPlanning(Family):
    id = "dispatch_planning"
    title = "Dispatch planning for one day's events"
    category = "logistics"
    summary = "Assign each event's load to truck trips (same-route sharing, weight and frame limits, fleet counts) at minimum cost."

    # ------------------------------------------------------------------ generate
    def generate(self, rng: random.Random, difficulty: int) -> tuple[str, dict[str, str], dict[str, Any]]:
        for _ in range(500):
            out = self._attempt(rng, difficulty)
            if out is not None:
                return out
        raise RuntimeError("could not generate a feasible dispatch instance")

    def _attempt(self, rng: random.Random, difficulty: int):  # type: ignore[no-untyped-def]
        import datetime as dt

        n_live = {1: 5, 2: 7, 3: 8}[difficulty]
        n_cancel = 0 if difficulty == 1 else 1
        use_slots = difficulty == 3
        routes = list(ROUTES[:3]) if difficulty == 1 else list(ROUTES)
        trucks = [TRUCKS[0], TRUCKS[1], TRUCKS[3]] if difficulty == 1 else list(TRUCKS)
        day = dt.date(2027, 1, 4) + dt.timedelta(days=rng.randrange(80))

        # fleet
        fleet: dict[str, dict[str, Any]] = {}
        for name, owner, cap, slots, (lo, hi), base in trucks:
            cost = {band: int(round(v * rng.uniform(0.9, 1.1) / 50) * 50) for band, v in base.items()}
            fleet[name] = {"owner": owner, "capacity_kg": cap, "slots": slots, "listed": rng.randint(lo, hi), "cost": cost}
        for name in fleet:
            fleet[name]["available"] = fleet[name]["listed"]
        workshop: tuple[str, int] | None = None
        if difficulty >= 2:
            name = rng.choice([n for n in fleet if fleet[n]["listed"] >= 1 and n != "Eicher 17 ft (hired)"])
            fleet[name]["available"] = fleet[name]["listed"] - 1
            workshop = (name, fleet[name]["available"])

        # events
        jobs = rng.sample(range(2100, 2999), n_live + n_cancel)
        venues = rng.sample(VENUES, n_live + n_cancel)
        events: list[dict[str, Any]] = []
        route_count: dict[str, int] = {}
        max_cap = max(f["capacity_kg"] for f in fleet.values()) * 1000
        for k in range(n_live + n_cancel):
            for _ in range(200):
                pool = [c for c in ITEM_BY_CODE if c != "DF" and (c != "DG" or rng.random() < 0.3)]
                codes = sorted(rng.sample(pool, rng.randint(2, 4)))
                if use_slots and rng.random() < 0.55:
                    codes = sorted([*codes, "DF"])
                qty = {}
                for c in codes:
                    choices = QTY[c]
                    if difficulty >= 2 and c in MESSY_QTY and rng.random() < 0.5:
                        choices = MESSY_QTY[c]
                    qty[c] = rng.choice(choices)
                w = _weight(qty)
                if 250_000 <= w <= max_cap:
                    break
            else:
                return None
            route = rng.choice(routes)
            if k < n_live:
                if route_count.get(route[0], 0) >= 4:
                    return None
                route_count[route[0]] = route_count.get(route[0], 0) + 1
            events.append({"job": f"JOB-{jobs[k]}", "venue": venues[k], "kind": rng.choice(EVENT_KINDS), "route": route, "qty": qty})
        cancelled = [events[-1]["job"]] if n_cancel else []

        # later additions to listed jobs
        additions: list[tuple[str, str, int]] = []
        if difficulty >= 2:
            live = [e for e in events if e["job"] not in cancelled]
            for e in rng.sample(live, 1 if difficulty == 2 else 2):
                code = rng.choice(["FC", "RT", "AC", "LP", "TR", "CR"])
                add = {
                    "FC": rng.choice([20, 25, 40, 50]),
                    "RT": rng.choice([2, 4, 5]),
                    "AC": rng.choice([2, 3, 4]),
                    "LP": rng.choice([4, 6, 8]),
                    "TR": rng.choice([2, 4]),
                    "CR": rng.choice([1, 2]),
                }[code]
                additions.append((e["job"], code, add))
                e.setdefault("added", {})
                e["added"][code] = e["added"].get(code, 0) + add

        truth_events: dict[str, dict[str, Any]] = {}
        for e in events:
            if e["job"] in cancelled:
                continue
            total = dict(e["qty"])
            for c, q in e.get("added", {}).items():
                total[c] = total.get(c, 0) + q
            w = _weight(total)
            if w > max_cap:
                return None
            truth_events[e["job"]] = {
                "route": e["route"][0],
                "band": e["route"][2],
                "weight_g": w,
                "frames": total.get("DF", 0) if use_slots else 0,
            }

        truth_fleet = {
            name: {"capacity_g": f["capacity_kg"] * 1000, "slots": f["slots"], "available": f["available"], "cost": dict(f["cost"])}
            for name, f in fleet.items()
        }
        best = _optimise(truth_events, truth_fleet, use_slots, sign=1)
        if best is None:
            return None
        cost, plan = best
        worst = _optimise(truth_events, truth_fleet, use_slots, sign=-1)
        if worst is None or worst[0] <= cost:
            return None  # make sure the choice matters

        files = {
            "dispatch_whatsapp.txt": self._render_note(rng, day, events, cancelled, additions, workshop),
            "item_weights.csv": self._render_items(rng),
            "fleet.csv": self._render_fleet(rng, fleet, use_slots),
            "dispatch_rules.md": self._render_rules(routes, use_slots, day, rng),
        }
        truth = {
            "events": truth_events,
            "fleet": truth_fleet,
            "use_slots": use_slots,
            "cancelled": cancelled,
            "optimal_cost": cost,
            "optimal_plan": plan,
        }
        return PROMPT.format(date=render_date(day, style="iso")), files, truth

    # ---------------------------------------------------------------- rendering
    @staticmethod
    def _render_note(rng: random.Random, day, events, cancelled, additions, workshop) -> str:  # type: ignore[no-untyped-def]
        import datetime as dt

        boss, helper = person(rng), person(rng)
        eve = day - dt.timedelta(days=1)
        stamp = eve.strftime("%d/%m/%y")
        out = [
            'WhatsApp chat export: "Meridian Dispatch" group',
            "",
            f"[{stamp}, 8:47 PM] {boss}: Kal ka dispatch list. Sab maal check karke load karna, weight ka dhyan rakhna",
            "",
        ]
        for e in events:
            route_no, route_name, _ = e["route"]
            n = route_no[1:]
            route_txt = rng.choice([f"route {route_no} ({route_name})", f"Rt-{n}", f"R-{n} route", f"({route_no} {route_name})"])
            out.append(f"{e['job']} | {e['kind']} @ {e['venue']} | {route_txt}")
            for code in sorted(e["qty"], key=lambda c: rng.random()):
                out.append("- " + _item_phrase(rng, code, e["qty"][code]))
            out.append("")
        clock = [9, 2]
        msgs: list[str] = []
        for job, code, add in additions:
            alias = rng.choice(ITEM_BY_CODE[code][2])
            msgs.append(f"{helper}: {job} me {add} {alias} aur add karo, guest badh gaye hain")
        if workshop is not None:
            name, avail = workshop
            msgs.append(
                f"{boss}: {name} workshop me hai, aaj sirf {avail} milegi"
                if avail
                else f"{boss}: {name} workshop me hai, aaj sirf 0 milegi (koi nahi)"
            )
        for job in cancelled:
            msgs.append(f"{boss}: {job} postpone ho gaya, aaj dispatch nahi hoga")
        if msgs:
            msgs.append(f"{helper}: Driver ko 500 advance de dena subah")
        rng.shuffle(msgs)
        for msg in msgs:
            clock[1] += rng.randint(3, 25)
            if clock[1] >= 60:
                clock = [clock[0] + 1, clock[1] - 60]
            out.append(f"[{stamp}, {clock[0]}:{clock[1]:02d} PM] {msg}")
        return "\n".join(out).rstrip() + "\n"

    @staticmethod
    def _render_items(rng: random.Random) -> str:
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(["item_code", "item", "also_called", "weight", "per"])
        for code, name, aliases, _unit, _size, label, grams in ITEMS:
            if grams < 10_000:
                text = rng.choice([f"{grams} g", f"{grams / 1000:g} kg"])
            elif grams >= 400_000:
                text = rng.choice([f"{grams / 1_000_000:g} t", f"{grams // 1000} kg"])
            else:
                text = f"{grams // 1000} kg"
            w.writerow([code, name, " / ".join(aliases), text, label])
        return buf.getvalue()

    @staticmethod
    def _render_fleet(rng: random.Random, fleet: dict[str, dict[str, Any]], use_slots: bool) -> str:
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        head = ["truck_type", "own_or_hired", "capacity_kg"]
        if use_slots:
            head.append("dome_frame_slots")
        head += ["available", "trip_cost_band_A", "trip_cost_band_B", "trip_cost_band_C"]
        w.writerow(head)
        for name, f in fleet.items():
            row = [name, f["owner"], f["capacity_kg"]]
            if use_slots:
                row.append(f["slots"])
            row.append(f["listed"])
            row += [render_inr(f["cost"][b], rng) for b in "ABC"]
            w.writerow(row)
        return buf.getvalue()

    @staticmethod
    def _render_rules(routes, use_slots: bool, day, rng: random.Random) -> str:  # type: ignore[no-untyped-def]
        lines = [
            f"# Dispatch rules ({COMPANY})",
            "",
            f"Dispatch day: {render_date(day, rng)}.",
            "",
            "## Routes and cost bands",
            "",
            "| route | area | cost band |",
            "|---|---|---|",
        ]
        lines += [f"| {r} | {area} | {band} |" for r, area, band in routes]
        lines += [
            "",
            "A trip's cost is the fleet sheet's trip cost for that truck type in the band of the route it runs on.",
            "",
            "## Rules",
            "",
            "1. Every job that is still on for the day must go out on exactly one trip. A job's whole load travels on one truck (loads are never split).",
            "2. One trip may carry several jobs only if they are all on the **same route**.",
            "3. The total weight on a trip may not exceed the truck's capacity (kg). Weigh each job's load from `item_weights.csv`.",
            "4. Items are weighed in whole packs: if a job needs part of a bundle, coil or 100 sqft lot, round **up** to the next whole pack "
            "(e.g. 45 chairs = 5 bundles of 10). Round each item per job, after adding any extra quantity asked for later.",
        ]
        if use_slots:
            lines.append(
                "5. Dome frame sets also need floor space: a truck can carry at most its `dome_frame_slots` frame sets in total on one trip, whatever the weight."
            )
        lines += [
            f"{6 if use_slots else 5}. Each truck type can make at most `available` trips today (one trip per truck).",
            f"{7 if use_slots else 6}. Messages posted in the group after the list override it: extra items are added to the job, a postponed job is not dispatched, "
            "and a truck in the workshop reduces how many of that type are available.",
            "",
            "Goal: the cheapest total trip cost that respects every rule.",
        ]
        return "\n".join(lines) + "\n"

    # ------------------------------------------------------------------ solve
    def solve(self, files: dict[str, str]) -> dict[str, Any]:
        # items
        alias_to_code: dict[str, str] = {}
        pack: dict[str, tuple[int, int]] = {}
        for row in csv.DictReader(io.StringIO(files["item_weights.csv"])):
            code = row["item_code"].strip()
            for alias in row["also_called"].split("/"):
                alias_to_code[alias.strip().lower()] = code
            alias_to_code[row["item"].strip().lower()] = code
            m = re.fullmatch(r"([\d.]+)\s*(kg|g|t)", row["weight"].strip())
            assert m, row["weight"]
            grams = round(float(m[1]) * {"kg": 1000, "g": 1, "t": 1_000_000}[m[2]])
            per = row["per"].strip()
            size_m = re.search(r"(\d+)", per)
            size = int(size_m[1]) if size_m else 1
            pack[code] = (size, grams)

        # fleet
        fleet: dict[str, dict[str, Any]] = {}
        for row in csv.DictReader(io.StringIO(files["fleet.csv"])):
            fleet[row["truck_type"]] = {
                "capacity_g": int(row["capacity_kg"]) * 1000,
                "slots": int(row.get("dome_frame_slots") or 0),
                "available": int(row["available"]),
                "cost": {b: round(parse_inr(row[f"trip_cost_band_{b}"])) for b in "ABC"},
            }
        use_slots = "dome_frame_slots" in files["fleet.csv"].splitlines()[0]

        # routes
        band_of = {m[1]: m[2] for m in re.finditer(r"^\|\s*(R\d)\s*\|[^|]*\|\s*([ABC])\s*\|", files["dispatch_rules.md"], re.MULTILINE)}

        aliases = sorted(alias_to_code, key=len, reverse=True)

        def find_code(text: str) -> str:
            low = text.lower()
            for a in aliases:
                if a in low:
                    return alias_to_code[a]
            raise ValueError(f"no item in {text!r}")

        jobs: dict[str, dict[str, Any]] = {}
        order: list[str] = []
        current: str | None = None
        cancelled: set[str] = set()
        for line in files["dispatch_whatsapp.txt"].splitlines():
            head = re.match(r"^(JOB-\d+)\s*\|(.*)$", line)
            if head:
                current = head[1]
                rm = re.search(r"\bR(?:t)?-?(\d)\b", head[2])
                assert rm, line
                jobs[current] = {"route": f"R{rm[1]}", "qty": {}}
                order.append(current)
                continue
            if line.startswith("- ") and current:
                code = find_code(line[2:])
                qm = re.search(r"(\d+)", line)
                assert qm
                jobs[current]["qty"][code] = jobs[current]["qty"].get(code, 0) + int(qm[1])
                continue
            current = None if not line.strip() else current
            if not line.startswith("["):
                continue
            text = line.split("] ", 1)[1].split(": ", 1)[1]
            m = re.search(r"(JOB-\d+) me (\d+) (.+?) aur add", text)
            if m:
                code = find_code(m[3])
                jobs[m[1]]["qty"][code] = jobs[m[1]]["qty"].get(code, 0) + int(m[2])
                continue
            m = re.search(r"(JOB-\d+) postpone", text)
            if m:
                cancelled.add(m[1])
                continue
            m = re.search(r"^(.*?) workshop me hai, aaj sirf (\d+)", text)
            if m:
                target = _norm(m[1])
                for name in fleet:
                    if _norm(name) == target:
                        fleet[name]["available"] = int(m[2])

        events: dict[str, dict[str, Any]] = {}
        for job in order:
            if job in cancelled:
                continue
            grams = 0
            for code, q in jobs[job]["qty"].items():
                size, g = pack[code]
                grams += math.ceil(q / size) * g
            route = jobs[job]["route"]
            events[job] = {
                "route": route,
                "band": band_of[route],
                "weight_g": grams,
                "frames": jobs[job]["qty"].get("DF", 0) if use_slots else 0,
            }
        best = _optimise(events, fleet, use_slots, sign=1)
        assert best is not None, "no feasible plan"
        cost, plan = best
        return {"trips": plan, "total_cost": cost}

    # ------------------------------------------------------------------ grade
    @safe_grade
    def grade(self, answer: Any, truth: dict[str, Any]) -> Grade:
        ans = as_dict(answer, "answer")
        trips = ans.get("trips")
        if not isinstance(trips, list) or not trips:
            raise GradeError("`trips` must be a non-empty list")
        events = truth["events"]
        fleet = truth["fleet"]
        by_norm = {_norm(n): n for n in fleet}
        parsed: list[tuple[str | None, list[str], str]] = []
        for k, trip in enumerate(trips):
            trip = as_dict(trip, f"trips[{k}]")
            raw_type = trip.get("truck_type")
            evs = trip.get("events")
            if not isinstance(raw_type, str) or not isinstance(evs, list) or not all(isinstance(e, str) for e in evs) or not evs:
                raise GradeError(f"trips[{k}] needs a string `truck_type` and a non-empty list of job numbers in `events`")
            parsed.append((by_norm.get(_norm(raw_type)), [e.strip().upper() for e in evs], raw_type))

        broken: list[str] = []
        checks: list[Check] = []

        # coverage
        seen: dict[str, int] = {}
        for _, evs, _ in parsed:
            for e in evs:
                seen[e] = seen.get(e, 0) + 1
        unknown = sorted(e for e in seen if e not in events)
        missing = sorted(e for e in events if e not in seen)
        repeated = sorted(e for e, n in seen.items() if n > 1 and e in events)
        ok = not (unknown or missing or repeated)
        checks.append(Check("every_job_exactly_once", ok, f"missing={missing} repeated={repeated} not_dispatchable={unknown}"))
        if not ok:
            broken.append("coverage")

        # same route
        mixed = [k for k, (_, evs, _) in enumerate(parsed) if len({events[e]["route"] for e in evs if e in events}) > 1]
        checks.append(Check("same_route_per_trip", not mixed, f"trips mixing routes: {mixed}"))
        if mixed:
            broken.append("route")

        # capacity / floor space / fleet
        over: list[int] = []
        over_slots: list[int] = []
        for k, (name, evs, _) in enumerate(parsed):
            if name is None:
                continue
            known = [e for e in evs if e in events]
            if sum(events[e]["weight_g"] for e in known) > fleet[name]["capacity_g"]:
                over.append(k)
            if truth["use_slots"] and sum(events[e]["frames"] for e in known) > fleet[name]["slots"]:
                over_slots.append(k)
        checks.append(Check("weight_capacity", not over, f"overloaded trips: {over}"))
        if over:
            broken.append("capacity")
        if truth["use_slots"]:
            checks.append(Check("dome_frame_space", not over_slots, f"trips with too many dome frames: {over_slots}"))
            if over_slots:
                broken.append("floor space")
        bad_types = sorted({raw for name, _, raw in parsed if name is None})
        used: dict[str, int] = {}
        for name, _, _ in parsed:
            if name is not None:
                used[name] = used.get(name, 0) + 1
        too_many = sorted(n for n, c in used.items() if c > fleet[n]["available"])
        fleet_ok = not bad_types and not too_many
        checks.append(Check("fleet_limits", fleet_ok, f"unknown truck types={bad_types} over availability={too_many}"))
        if not fleet_ok:
            broken.append("fleet")

        # cost of the agent's own plan
        plan_cost: float | None = 0.0
        for k, (name, evs, _) in enumerate(parsed):
            known = [e for e in evs if e in events]
            if name is None or not known or k in mixed:
                plan_cost = None
                break
            plan_cost += fleet[name]["cost"][events[known[0]]["band"]]
        if plan_cost is None:
            checks.append(Check("total_cost_stated", False, "plan cost undefined (unknown truck or mixed routes)"))
        else:
            checks.append(money_check("total_cost_stated", ans.get("total_cost"), plan_cost))

        opt = float(truth["optimal_cost"])
        if broken or plan_cost is None:
            checks.append(
                Check(
                    "cost_vs_optimum",
                    False,
                    f"plan infeasible ({', '.join(broken) or 'undefined cost'}); no objective credit",
                    weight=4,
                    credit=0.0,
                )
            )
        else:
            ratio = opt / plan_cost if plan_cost > 0 else 0.0
            at_opt = abs(plan_cost - opt) <= 1.0 + 1e-9
            checks.append(
                Check(
                    "cost_vs_optimum",
                    at_opt,
                    f"optimum {opt:.0f}, plan {plan_cost:.0f}",
                    weight=4,
                    credit=1.0 if at_opt else min(1.0, ratio),
                )
            )
        return Grade(tuple(checks))


# ---------------------------------------------------------------------- helpers


def _weight(qty: dict[str, int]) -> int:
    total = 0
    for code, q in qty.items():
        _, _, _, _, size, _, grams = ITEM_BY_CODE[code]
        total += math.ceil(q / size) * grams
    return total


def _item_phrase(rng: random.Random, code: str, q: int) -> str:
    alias = rng.choice(ITEM_BY_CODE[code][2])
    unit = ITEM_BY_CODE[code][3]
    if unit == "m":
        amt = f"{q} " + rng.choice(["m", "mtr", "meter"])
    elif unit == "sqft":
        amt = f"{q} " + rng.choice(["sqft", "sq ft"])
    else:
        amt = rng.choice([f"{q}", f"{q} nos", f"{q} pcs"])
    return rng.choice([f"{alias} {amt}", f"{amt} {alias}", f"{alias} x {amt}"])


def _partitions(items: list[str]):  # type: ignore[no-untyped-def]
    if not items:
        yield []
        return
    first, rest = items[0], items[1:]
    for p in _partitions(rest):
        yield [[first], *p]
        for i in range(len(p)):
            yield [*p[:i], [first, *p[i]], *p[i + 1 :]]


def _optimise(events: dict[str, dict[str, Any]], fleet: dict[str, dict[str, Any]], use_slots: bool, sign: int = 1):  # type: ignore[no-untyped-def]
    """Exact optimum (sign=1: cheapest, sign=-1: most expensive) feasible plan, or None.

    Per route: enumerate every set partition of its jobs and every truck type for every block.
    Across routes: dynamic programming over the vector of trips used per truck type.
    """
    types = list(fleet)
    avail = tuple(fleet[t]["available"] for t in types)
    by_route: dict[str, list[str]] = {}
    for job in sorted(events):
        by_route.setdefault(events[job]["route"], []).append(job)
    states: dict[tuple[int, ...], tuple[float, list[dict[str, Any]]]] = {tuple(0 for _ in types): (0.0, [])}
    for route in sorted(by_route):
        jobs = by_route[route]
        band = events[jobs[0]]["band"]
        options: dict[tuple[int, ...], tuple[float, list[dict[str, Any]]]] = {}
        for part in _partitions(jobs):
            per_block = []
            for block in part:
                w = sum(events[j]["weight_g"] for j in block)
                f = sum(events[j]["frames"] for j in block) if use_slots else 0
                ok = [i for i, t in enumerate(types) if fleet[t]["capacity_g"] >= w and (not use_slots or fleet[t]["slots"] >= f)]
                if not ok:
                    break
                per_block.append(ok)
            else:
                for choice in itertools.product(*per_block):
                    usage = [0] * len(types)
                    for i in choice:
                        usage[i] += 1
                    key = tuple(usage)
                    if any(u > a for u, a in zip(key, avail, strict=True)):
                        continue
                    cost = sum(fleet[types[i]]["cost"][band] for i in choice)
                    if key not in options or sign * cost < sign * options[key][0]:
                        trips = [{"truck_type": types[i], "events": sorted(block)} for i, block in zip(choice, part, strict=True)]
                        options[key] = (cost, trips)
        new: dict[tuple[int, ...], tuple[float, list[dict[str, Any]]]] = {}
        for used, (c0, t0) in states.items():
            for add, (c1, t1) in options.items():
                key = tuple(a + b for a, b in zip(used, add, strict=True))
                if any(u > a for u, a in zip(key, avail, strict=True)):
                    continue
                if key not in new or sign * (c0 + c1) < sign * new[key][0]:
                    new[key] = (c0 + c1, t0 + t1)
        states = new
        if not states:
            return None
    best = min(states.values(), key=lambda v: sign * v[0])
    trips = sorted(best[1], key=lambda t: (t["events"][0], t["truck_type"]))
    return int(best[0]), trips


PROMPT = """# Task: plan tomorrow's truck dispatch ({date})

You run the dispatch desk at Meridian Event Services. The job list for the day, and the
messages that came after it, are in `dispatch_whatsapp.txt`. Item weights are in
`item_weights.csv` (note the mixed units and pack sizes), trucks and trip prices in
`fleet.csv`, and the rules and route bands in `dispatch_rules.md`.

Build the **cheapest** set of truck trips that follows every rule, and write `answer.json`:

```json
{{
  "trips": [
    {{"truck_type": "Tata 407", "events": ["JOB-2101", "JOB-2140"]}},
    {{"truck_type": "Tata Ace", "events": ["JOB-2177"]}}
  ],
  "total_cost": 4100
}}
```

- `truck_type` is a name from `fleet.csv`; `events` are job numbers exactly as in the list.
- Every job still on for the day appears in exactly one trip; postponed jobs appear nowhere.
- `total_cost` is the sum of your trips' costs in rupees.

You are graded on whether the plan is feasible and on how close its cost is to the true minimum.
"""
