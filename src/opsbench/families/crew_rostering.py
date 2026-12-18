"""Crew rostering: staff a few days of event shifts at the lowest wage bill.

The operations manager must put technicians on event shifts for two to four
days. Skills, wages and home bases are in a crew sheet, leave is scattered
through Hinglish WhatsApp notes (one of which may be taken back later), and
events outside a person's home city cost a travel allowance. Rules limit each
person to one event a day and, at higher difficulty, cap consecutive working
days and require a senior on every crew. When demand cannot be fully met the
plan must first fill as many slots as possible and only then be cheapest.

The reference optimum is exact: for each day every feasible crew assignment is
enumerated (keyed by who works), and the days are chained by dynamic
programming over each person's current run of consecutive working days.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import random
import re
from typing import Any

from opsbench.core import Check, Family, Grade, GradeError, as_dict, money_check, safe_grade
from opsbench.fmt import parse_date, parse_inr, render_date, render_inr
from opsbench.names import EVENT_KINDS, FIRST_NAMES, SURNAMES, VENUES

SKILLS = ("electrician", "ac_technician", "rigger", "helper")
SKILL_WORDS = {
    "electrician": ("Electrician", "electrician", "Elec."),
    "ac_technician": ("AC technician", "AC tech", "AC mechanic"),
    "rigger": ("Rigger", "rigger", "Rigging"),
    "helper": ("Helper", "helper", "Helpers"),
}
BASE_WAGE = {"electrician": (1100, 1400), "ac_technician": (1200, 1600), "rigger": (900, 1200), "helper": (600, 800)}
CITIES = ("Ujjain", "Indore", "Dewas")
ALLOWANCE = {"Ujjain": 300, "Indore": 350, "Dewas": 250}


def _skill_of(text: str) -> str:
    low = text.lower()
    if "elec" in low:
        return "electrician"
    if re.search(r"\bac\b", low):
        return "ac_technician"
    if "rig" in low:
        return "rigger"
    if "help" in low:
        return "helper"
    raise ValueError(f"unknown skill {text!r}")


class CrewRostering(Family):
    id = "crew_rostering"
    title = "Crew rostering for event shifts"
    category = "workforce"
    summary = "Assign technicians to multi-day event shifts (skills, leave, rest and senior rules), maximising coverage then minimising wages and allowances."

    # ------------------------------------------------------------------ generate
    def generate(self, rng: random.Random, difficulty: int) -> tuple[str, dict[str, str], dict[str, Any]]:
        for _ in range(300):
            out = self._attempt(rng, difficulty)
            if out is not None:
                return out
        raise RuntimeError("could not generate a crew rostering instance")

    def _attempt(self, rng: random.Random, difficulty: int):  # type: ignore[no-untyped-def]
        n_days = {1: 2, 2: 3, 3: 4}[difficulty]
        n_crew = {1: 7, 2: 8, 3: 9}[difficulty]
        max_consec = None if difficulty == 1 else n_days - 1
        need_senior = difficulty == 3
        start = dt.date(2027, rng.randint(1, 11), rng.randint(2, 22))
        days = [start + dt.timedelta(days=k) for k in range(n_days)]

        firsts = rng.sample(FIRST_NAMES, n_crew)
        crew: dict[str, dict[str, Any]] = {}
        for fn in firsts:
            k = 1 if rng.random() < 0.45 else 2
            skills = sorted(rng.sample(SKILLS, k), key=SKILLS.index)
            lo, hi = max(BASE_WAGE[s] for s in skills)
            senior = need_senior and rng.random() < 0.4
            wage = int(round(rng.uniform(lo, hi) / 50) * 50) + (250 if senior else 0)
            home = rng.choices(CITIES, weights=(6, 3, 2))[0]
            crew[f"{fn} {rng.choice(SURNAMES)}"] = {"first": fn, "skills": skills, "wage": wage, "home": home, "senior": senior}
        if need_senior and sum(c["senior"] for c in crew.values()) < 3:
            return None
        allowance = {c: int(round(v * rng.uniform(0.85, 1.2) / 50) * 50) for c, v in ALLOWANCE.items()}

        # events
        n_events = {1: 2, 2: 3, 3: 4}[difficulty]
        venues = rng.sample(VENUES, n_events)
        codes = rng.sample(range(11, 99), n_events)
        events: list[dict[str, Any]] = []
        for k in range(n_events):
            span = rng.randint(1, min(2, n_days))
            first = rng.randrange(n_days - span + 1)
            demand_skills = rng.sample(SKILLS, rng.randint(2, 3))
            demand = {s: rng.randint(1, 2 if s != "helper" else 3) for s in sorted(demand_skills, key=SKILLS.index)}
            events.append(
                {
                    "code": f"EV-{codes[k]}",
                    "label": f"{rng.choice(EVENT_KINDS)} at {venues[k]}",
                    "city": rng.choices(CITIES, weights=(5, 3, 2))[0],
                    "days": [days[d] for d in range(first, first + span)],
                    "demand": demand,
                }
            )
        for d in days:
            todays = [e for e in events if d in e["days"]]
            if not todays or sum(sum(e["demand"].values()) for e in todays) > 7:
                return None

        # leave notes
        names = sorted(crew)
        notes: list[tuple[str, str, set[dt.date]]] = []  # (kind, person, dates)
        on_leave = rng.sample(names, {1: 2, 2: 3, 3: 4}[difficulty])
        for p in on_leave:
            kind = rng.choice(["two", "one", "range", "through"])
            if kind == "two" and n_days >= 2:
                pick = sorted(rng.sample(days, 2))
            elif kind == "range" and n_days >= 3:
                a = rng.randrange(n_days - 1)
                b = rng.randrange(a + 1, n_days)
                pick = days[a : b + 1]
            elif kind == "through":
                pick = days[: rng.randint(1, n_days - 1)]
            else:
                kind = "one"
                pick = [rng.choice(days)]
            notes.append((kind, p, set(pick)))
        revoked = rng.choice(on_leave) if difficulty >= 2 else None

        unavailable: dict[str, set[dt.date]] = {p: set() for p in names}
        for _, p, ds in notes:
            unavailable[p] |= ds
        if revoked:
            unavailable[revoked] = set()

        problem = _problem_from(days, events, crew, unavailable, allowance, max_consec, need_senior)
        best = _optimise(problem, sign=1)
        worst = _optimise(problem, sign=-1)
        if best is None or worst is None or worst[1] <= best[1]:
            return None
        filled, cost, plan = best
        total_demand = sum(sum(e["demand"].values()) * len(e["days"]) for e in events)
        if difficulty == 1 and filled < total_demand:
            return None  # keep the easiest level fully staffable

        files = {
            "crew.csv": self._render_crew(rng, crew, need_senior),
            "demand.md": self._render_demand(rng, days, events, allowance),
            "availability_whatsapp.txt": self._render_notes(rng, days, notes, revoked, crew),
            "roster_rules.md": self._render_rules(max_consec, need_senior),
        }
        truth = {
            **problem,
            "max_filled": filled,
            "total_demand": total_demand,
            "optimal_cost": cost,
            "optimal_plan": plan,
        }
        return PROMPT.format(start=days[0].isoformat(), end=days[-1].isoformat()), files, truth

    # ---------------------------------------------------------------- rendering
    @staticmethod
    def _render_crew(rng: random.Random, crew: dict[str, dict[str, Any]], need_senior: bool) -> str:
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        head = ["name", "skills", "daily_wage", "home_base"]
        if need_senior:
            head.append("senior")
        w.writerow(head)
        for name in sorted(crew, key=lambda n: rng.random()):
            c = crew[name]
            skills = rng.choice([" / ", ", ", " + "]).join(rng.choice(SKILL_WORDS[s]) for s in c["skills"])
            row = [name, skills, render_inr(c["wage"], rng), c["home"]]
            if need_senior:
                row.append("Y" if c["senior"] else rng.choice(["N", ""]))
            w.writerow(row)
        return buf.getvalue()

    @staticmethod
    def _render_demand(rng: random.Random, days, events, allowance) -> str:  # type: ignore[no-untyped-def]
        out = ["# Crew demand", ""]
        for d in days:
            out.append(f"## {render_date(d, rng)} ({d.strftime('%A')})")
            out.append("")
            for e in events:
                if d not in e["days"]:
                    continue
                needs = ", ".join(f"{n} {rng.choice(SKILL_WORDS[s])}" for s, n in e["demand"].items())
                out.append(f"- {e['code']} | {e['label']} | city: {e['city']} | needs: {needs}")
            out.append("")
        out += [
            "## Out-of-city allowance",
            "",
            "Paid per person per day worked when the event's city is **not** the person's home base.",
            "",
            "| event city | allowance per person per day |",
            "|---|---|",
        ]
        out += [f"| {c} | {render_inr(v, rng)} |" for c, v in allowance.items()]
        return "\n".join(out) + "\n"

    @staticmethod
    def _render_notes(rng: random.Random, days, notes, revoked, crew) -> str:  # type: ignore[no-untyped-def]
        sup = f"{rng.choice([f for f in FIRST_NAMES if f not in {c['first'] for c in crew.values()}])} (supervisor)"
        msgs = []
        for kind, p, ds in notes:
            fn = crew[p]["first"]
            ds = sorted(ds)
            if kind == "two":
                a, b = ds
                msgs.append(
                    rng.choice([f"{fn} ki {a.day} aur {b.day} ko chutti hai", f"{fn} ka {a.day} aur {b.day} ko gaon jaane ka plan hai"])
                )
            elif kind == "one":
                msgs.append(f"{fn} ki {render_date(ds[0], rng)} ko chutti hai")
            elif kind == "range":
                msgs.append(f"{fn} ki {ds[0].day} se {ds[-1].day} tak chutti hai, ghar me shaadi hai")
            else:
                msgs.append(f"{fn} {ds[-1].day} tak dusri site pe busy hai")
        msgs.append("Sab log time pe report karna, late aane wale ka half day katega")
        rng.shuffle(msgs)
        if revoked:
            msgs.append(f"Update: {crew[revoked]['first']} ka plan cancel ho gaya, sab din available hai")
        stamp = (days[0] - dt.timedelta(days=2)).strftime("%d/%m/%y")
        out = ['WhatsApp chat export: "Meridian Site Crew" group', ""]
        minute = 5
        for m in msgs:
            minute += rng.randint(2, 9)
            out.append(f"[{stamp}, 7:{minute:02d} PM] {sup}: {m}")
        return "\n".join(out) + "\n"

    @staticmethod
    def _render_rules(max_consec, need_senior: bool) -> str:  # type: ignore[no-untyped-def]
        lines = [
            "# Rostering rules (Meridian Event Services)",
            "",
            "1. A person works at most **one event per day**, and only in a skill listed for them in `crew.csv`.",
            "2. Nobody is rostered on a day they are on leave. Leave comes from the crew group chat; dates there are days of the roster's month, "
            '"X se Y tak" and "Y tak" include day Y, and a later message about the same person replaces what was said before.',
            "3. Never put more people on an event-skill than it needs.",
        ]
        k = 4
        if max_consec is not None:
            lines.append(f"{k}. Rest rule: nobody works more than **{max_consec} days in a row**.")
            k += 1
        if need_senior:
            lines.append(
                f"{k}. Every event crew that is sent out on a day must include at least one person marked `senior` = Y (in any skill)."
            )
            k += 1
        lines += [
            f"{k}. Cost of a person-day = their daily wage, plus the out-of-city allowance of the event's city if that city is not their home base.",
            "",
            "## Objective",
            "",
            "First fill as many demanded slots as possible. Among plans that fill that many, choose the one with the lowest total cost.",
            "If some slots cannot be filled, list them under `unfilled`.",
        ]
        return "\n".join(lines) + "\n"

    # ------------------------------------------------------------------ solve
    def solve(self, files: dict[str, str]) -> dict[str, Any]:
        crew: dict[str, dict[str, Any]] = {}
        first_to_name: dict[str, str] = {}
        for row in csv.DictReader(io.StringIO(files["crew.csv"])):
            skills = sorted({_skill_of(s) for s in re.split(r"\s*[/,+]\s*", row["skills"]) if s.strip()}, key=SKILLS.index)
            crew[row["name"]] = {
                "skills": skills,
                "wage": round(parse_inr(row["daily_wage"])),
                "home": row["home_base"].strip(),
                "senior": (row.get("senior") or "").strip().upper() == "Y",
            }
            first_to_name[row["name"].split()[0]] = row["name"]
        need_senior = "senior" in files["crew.csv"].splitlines()[0]

        days: list[dt.date] = []
        events: dict[dt.date, dict[str, dict[str, Any]]] = {}
        allowance: dict[str, int] = {}
        current: dt.date | None = None
        for line in files["demand.md"].splitlines():
            m = re.match(r"^## (.+?) \(\w+\)$", line)
            if m:
                current = parse_date(m[1])
                days.append(current)
                events[current] = {}
                continue
            m = re.match(r"^- (EV-\d+) \|.*\| city: (\w+) \| needs: (.+)$", line)
            if m and current:
                demand: dict[str, int] = {}
                for part in m[3].split(","):
                    n, word = part.strip().split(" ", 1)
                    s = _skill_of(word)
                    demand[s] = demand.get(s, 0) + int(n)
                events[current][m[1]] = {"city": m[2], "demand": demand}
                continue
            m = re.match(r"^\| (\w+) \| (.+?) \|$", line)
            if m and m[1] != "event":
                allowance[m[1]] = round(parse_inr(m[2]))
        month_days = {d.day: d for d in days}

        unavailable: dict[str, set[dt.date]] = {n: set() for n in crew}
        for line in files["availability_whatsapp.txt"].splitlines():
            if not line.startswith("["):
                continue
            text = line.split("] ", 1)[1].split(": ", 1)[1]
            text = text.removeprefix("Update: ")
            fn = text.split()[0]
            if fn not in first_to_name:
                continue
            name = first_to_name[fn]
            rest = re.sub(r"^\s*(?:ki|ka)\s+", " ", text[len(fn) :])
            if "sab din available" in rest:
                unavailable[name] = set()
                continue
            new: set[dt.date] = set()
            if m := re.search(r"(\d+) se (\d+) tak", rest):
                new = {d for d in days if int(m[1]) <= d.day <= int(m[2])}
            elif m := re.search(r"^\s*(\d+) aur (\d+) ", rest):
                new = {month_days[int(x)] for x in (m[1], m[2]) if int(x) in month_days}
            elif m := re.search(r"^\s*(\d+) tak", rest):
                new = {d for d in days if d.day <= int(m[1])}
            elif m := re.search(r"^\s*(.+?) ko chutti", rest):
                new = {parse_date(m[1])}
            unavailable[name] = new

        rules = files["roster_rules.md"]
        mc = re.search(r"more than \*\*(\d+) days in a row", rules)
        max_consec = int(mc[1]) if mc else None
        problem = {
            "days": [d.isoformat() for d in days],
            "events": {d.isoformat(): events[d] for d in days},
            "crew": crew,
            "unavailable": {p: sorted(x.isoformat() for x in ds) for p, ds in unavailable.items() if ds},
            "allowance": allowance,
            "max_consecutive": max_consec,
            "need_senior": need_senior,
        }
        best = _optimise(problem, sign=1)
        assert best is not None
        _, cost, plan = best
        return {"assignments": plan, "unfilled": _unfilled(problem, plan), "total_cost": cost}

    # ------------------------------------------------------------------ grade
    @safe_grade
    def grade(self, answer: Any, truth: dict[str, Any]) -> Grade:
        ans = as_dict(answer, "answer")
        rows = ans.get("assignments")
        if not isinstance(rows, list):
            raise GradeError("`assignments` must be a list")
        if not rows and truth["max_filled"] > 0:
            raise GradeError("`assignments` is empty")
        crew = truth["crew"]
        by_key = {n.lower(): n for n in crew}
        by_first = {n.split()[0].lower(): n for n in crew}
        events = truth["events"]
        unavailable = {p: set(ds) for p, ds in truth["unavailable"].items()}

        parsed: list[tuple[str, str, str, str]] = []
        invalid: list[int] = []
        for k, row in enumerate(rows):
            row = as_dict(row, f"assignments[{k}]")
            fields = [row.get(f) for f in ("date", "event", "person", "skill")]
            if not all(isinstance(f, str) for f in fields):
                raise GradeError(f"assignments[{k}] needs string date, event, person and skill")
            date, event, who, skill = (f.strip() for f in fields)  # type: ignore[union-attr]
            name = by_key.get(who.lower()) or by_first.get(who.lower())
            skill = skill.lower().replace(" ", "_")
            if date not in events or event.upper() not in events[date] or name is None or skill not in SKILLS:
                invalid.append(k)
                continue
            parsed.append((date, event.upper(), name, skill))

        checks: list[Check] = []
        broken: list[str] = []

        def rule(name: str, bad: list[Any], detail: str) -> None:
            checks.append(Check(name, not bad, f"{detail}: {bad[:8]}" if bad else "ok"))
            if bad:
                broken.append(name)

        count: dict[tuple[str, str, str], int] = {}
        for date, ev, _, skill in parsed:
            count[(date, ev, skill)] = count.get((date, ev, skill), 0) + 1
        over = sorted(f"{d} {e} {s}" for (d, e, s), n in count.items() if n > events[d][e]["demand"].get(s, 0))
        rule("valid_entries", [f"row {k}" for k in invalid] + over, "unknown date/event/person/skill or more people than demanded")
        rule("skill_held", sorted({f"{n} as {s}" for _, _, n, s in parsed if s not in crew[n]["skills"]}), "person lacks the skill")
        per_day: dict[tuple[str, str], int] = {}
        for date, _, name, _ in parsed:
            per_day[(date, name)] = per_day.get((date, name), 0) + 1
        rule("one_event_per_day", sorted(f"{n} on {d}" for (d, n), c in per_day.items() if c > 1), "double-booked")
        rule(
            "leave_respected", sorted({f"{n} on {d}" for d, _, n, _ in parsed if d in unavailable.get(n, set())}), "rostered while on leave"
        )
        if truth["max_consecutive"] is not None:
            runs: list[str] = []
            for n in crew:
                run = 0
                for d in truth["days"]:
                    run = run + 1 if (d, n) in per_day else 0
                    if run > truth["max_consecutive"]:
                        runs.append(n)
                        break
            rule("rest_rule", runs, "works too many days in a row")
        if truth["need_senior"]:
            crews: dict[tuple[str, str], bool] = {}
            for date, ev, name, _ in parsed:
                crews[(date, ev)] = crews.get((date, ev), False) or crew[name]["senior"]
            rule("senior_on_every_crew", sorted(f"{e} on {d}" for (d, e), s in crews.items() if not s), "crew without a senior")

        filled = sum(min(n, events[d][e]["demand"].get(s, 0)) for (d, e, s), n in count.items())
        best = truth["max_filled"]
        checks.append(
            Check(
                "slots_filled", filled == best, f"filled {filled}, maximum possible {best}", weight=2, credit=filled / best if best else 1.0
            )
        )

        want_unfilled = {}
        for d, evs in events.items():
            for e, info in evs.items():
                for s, need in info["demand"].items():
                    gap = need - min(need, count.get((d, e, s), 0))
                    if gap > 0:
                        want_unfilled[(d, e, s)] = gap
        got_unfilled: dict[tuple[str, str, str], int] = {}
        raw = ans.get("unfilled", [])
        if not isinstance(raw, list):
            raise GradeError("`unfilled` must be a list")
        for k, u in enumerate(raw):
            u = as_dict(u, f"unfilled[{k}]")
            key = (
                str(u.get("date", "")).strip(),
                str(u.get("event", "")).strip().upper(),
                str(u.get("skill", "")).strip().lower().replace(" ", "_"),
            )
            cnt = u.get("count")
            if not isinstance(cnt, int) or isinstance(cnt, bool):
                raise GradeError(f"unfilled[{k}].count must be an integer")
            got_unfilled[key] = got_unfilled.get(key, 0) + cnt
        checks.append(
            Check(
                "unfilled_listed",
                got_unfilled == want_unfilled,
                f"expected {sorted(want_unfilled.items())}, got {sorted(got_unfilled.items())}",
            )
        )

        cost = 0
        for date, ev, name, _ in parsed:
            cost += crew[name]["wage"]
            city = events[date][ev]["city"]
            if city != crew[name]["home"]:
                cost += truth["allowance"][city]
        checks.append(money_check("total_cost_stated", ans.get("total_cost"), cost))

        opt = float(truth["optimal_cost"])
        if broken:
            checks.append(
                Check("cost_vs_optimum", False, f"plan infeasible ({', '.join(broken)}); no objective credit", weight=4, credit=0.0)
            )
        elif filled < best:
            checks.append(
                Check("cost_vs_optimum", False, "plan fills fewer slots than possible; cost is not compared", weight=4, credit=0.0)
            )
        else:
            at_opt = abs(cost - opt) <= 1.0 + 1e-9
            ratio = opt / cost if cost > 0 else 0.0
            checks.append(
                Check("cost_vs_optimum", at_opt, f"optimum {opt:.0f}, plan {cost:.0f}", weight=4, credit=1.0 if at_opt else min(1.0, ratio))
            )
        return Grade(tuple(checks))


# ---------------------------------------------------------------------- helpers


def _problem_from(days, events, crew, unavailable, allowance, max_consec, need_senior) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    return {
        "days": [d.isoformat() for d in days],
        "events": {
            d.isoformat(): {e["code"]: {"city": e["city"], "demand": dict(e["demand"])} for e in events if d in e["days"]} for d in days
        },
        "crew": {n: {"skills": c["skills"], "wage": c["wage"], "home": c["home"], "senior": c["senior"]} for n, c in crew.items()},
        "unavailable": {p: sorted(x.isoformat() for x in ds) for p, ds in unavailable.items() if ds},
        "allowance": allowance,
        "max_consecutive": max_consec,
        "need_senior": need_senior,
    }


def _unfilled(problem: dict[str, Any], plan: list[dict[str, str]]) -> list[dict[str, Any]]:
    count: dict[tuple[str, str, str], int] = {}
    for a in plan:
        key = (a["date"], a["event"], a["skill"])
        count[key] = count.get(key, 0) + 1
    out = []
    for d in problem["days"]:
        for e in sorted(problem["events"][d]):
            for s, need in problem["events"][d][e]["demand"].items():
                gap = need - count.get((d, e, s), 0)
                if gap > 0:
                    out.append({"date": d, "event": e, "skill": s, "count": gap})
    return out


def _day_table(
    problem: dict[str, Any], day: str, people: list[str], sign: int
) -> list[tuple[int, int, int, tuple[tuple[str, str, str], ...]]]:
    """Every crew set W (bitmask over ``people``) that can be sent out on ``day``, with its best (filled, cost, assignment)."""
    evs = problem["events"][day]
    slots = [(e, s) for e in sorted(evs) for s in evs[e]["demand"]]
    ev_index = {e: i for i, e in enumerate(sorted(evs))}
    cap = tuple(evs[e]["demand"][s] for e, s in slots)
    unavailable = problem["unavailable"]
    need_senior = problem["need_senior"]
    # state: (remaining, crew_present bits, senior_present bits, W) -> (cost, assignment)
    states: dict[tuple[tuple[int, ...], int, int, int], tuple[int, tuple[tuple[str, str, str], ...]]] = {(cap, 0, 0, 0): (0, ())}
    for idx, name in enumerate(people):
        info = problem["crew"][name]
        if day in unavailable.get(name, ()):
            continue
        options = [k for k, (_, s) in enumerate(slots) if s in info["skills"]]
        if not options:
            continue
        new = dict(states)
        for (rem, present, senior, w), (cost, assign) in states.items():
            for k in options:
                if rem[k] == 0:
                    continue
                e, s = slots[k]
                c = cost + info["wage"] + (problem["allowance"][evs[e]["city"]] if evs[e]["city"] != info["home"] else 0)
                r = rem[:k] + (rem[k] - 1,) + rem[k + 1 :]
                bit = 1 << ev_index[e]
                key = (r, present | bit, senior | (bit if info["senior"] else 0), w | (1 << idx))
                if key not in new or sign * c < sign * new[key][0]:
                    new[key] = (c, (*assign, (e, name, s)))
        states = new
    total = sum(cap)
    best: dict[int, tuple[int, int, tuple[tuple[str, str, str], ...]]] = {}
    for (rem, present, senior, w), (cost, assign) in states.items():
        if need_senior and present & ~senior:
            continue
        filled = total - sum(rem)
        if w not in best or (filled, -sign * cost) > (best[w][0], -sign * best[w][1]):
            best[w] = (filled, cost, assign)
    return [(w, f, c, a) for w, (f, c, a) in sorted(best.items())]


def _optimise(problem: dict[str, Any], sign: int = 1):  # type: ignore[no-untyped-def]
    """Lexicographic optimum: max slots filled, then min (sign=1) or max (sign=-1) cost."""
    people = sorted(problem["crew"])
    days = problem["days"]
    cap = problem["max_consecutive"]
    n = len(people)
    states: dict[tuple[int, ...], tuple[int, int, tuple[tuple[str, str, str, str], ...]]] = {tuple([0] * n): (0, 0, ())}
    for k, day in enumerate(days):
        table = _day_table(problem, day, people, sign)
        left = len(days) - k - 1
        new: dict[tuple[int, ...], tuple[int, int, tuple[tuple[str, str, str, str], ...]]] = {}
        for run, (f0, c0, plan) in states.items():
            for w, f1, c1, assign in table:
                if cap is not None and any(run[i] >= cap for i in range(n) if w >> i & 1):
                    continue
                nxt = []
                for i in range(n):
                    r = run[i] + 1 if w >> i & 1 else 0
                    if cap is None or r + left <= cap:
                        r = 0  # can never break the rest rule from here
                    nxt.append(r)
                key = tuple(nxt)
                val = (f0 + f1, c0 + c1)
                if key not in new or (val[0], -sign * val[1]) > (new[key][0], -sign * new[key][1]):
                    new[key] = (val[0], val[1], plan + tuple((day, e, p, s) for e, p, s in assign))
        states = new
    if not states:
        return None
    f, c, plan = max(states.values(), key=lambda v: (v[0], -sign * v[1]))
    rows = [{"date": d, "event": e, "person": p, "skill": s} for d, e, p, s in sorted(plan)]
    return f, c, rows


PROMPT = """# Task: roster the site crew ({start} to {end})

You plan manpower at Meridian Event Services. The events and how many people of each skill
they need are in `demand.md`, the crew with skills, daily wages and home base in `crew.csv`,
and leave in the crew WhatsApp group `availability_whatsapp.txt`. Follow `roster_rules.md`.

Fill as many slots as possible, then make the plan as cheap as possible. Write `answer.json`:

```json
{{
  "assignments": [
    {{"date": "2027-03-14", "event": "EV-21", "person": "Tarun Sharma", "skill": "electrician"}},
    {{"date": "2027-03-14", "event": "EV-21", "person": "Neha Joshi", "skill": "helper"}}
  ],
  "unfilled": [
    {{"date": "2027-03-15", "event": "EV-40", "skill": "rigger", "count": 1}}
  ],
  "total_cost": 5450
}}
```

- `date` is ISO `YYYY-MM-DD`; `person` is the full name from `crew.csv`;
  `skill` is one of `electrician`, `ac_technician`, `rigger`, `helper`.
- `unfilled` lists every demanded slot your plan leaves empty (use `[]` if none).
- `total_cost` is wages plus allowances for your assignments, in rupees.

You are graded on feasibility, on coverage, and on how close your cost is to the true minimum.
"""
