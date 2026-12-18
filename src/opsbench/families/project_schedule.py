"""Project schedule: earliest completion and critical path of a dome-and-cooling install.

A site engineer plans the build of a dome tent with air conditioning for an
event. Activities have durations in hours, finish-to-start links (some with a
curing lag that runs on the clock), and calendars: a daily working window, a
narrower window for crane work, a site holiday and a gate that opens late on
day one. WhatsApp messages later change a duration or add a dependency. At
difficulty 3 a single crane is shared by two activities that must not overlap.

The agent reports the earliest completion, the critical path and the latest
start of two activities. Time runs in whole hours; the reference solver
simulates the calendars hour by hour (forward and backward passes) and, for the
crane, tries every order of the crane activities and keeps the fastest.
"""

from __future__ import annotations

import datetime as dt
import itertools
import random
import re
from typing import Any

from opsbench.core import Check, Family, Grade, as_dict, safe_grade, set_check
from opsbench.fmt import parse_date, render_date
from opsbench.names import VENUES, person

# id -> (name, uses crane, duration range)
ACTIVITIES = {
    "A01": ("Site levelling and marking", False, (3, 8)),
    "A02": ("Base plate fixing and grouting", False, (3, 7)),
    "A03": ("Earthing and cable trenching", False, (3, 7)),
    "A04": ("Dome frame erection", True, (5, 11)),
    "A05": ("Roofing fabric stretching", False, (3, 8)),
    "A06": ("Flooring and carpet laying", False, (4, 9)),
    "A07": ("AC ducting", False, (3, 8)),
    "A08": ("Electrical wiring and DB panel", False, (3, 8)),
    "A09": ("Decor and lighting", False, (4, 10)),
    "A10": ("Testing and commissioning", False, (2, 4)),
    "A11": ("Client walk-through and handover", False, (1, 2)),
    "A12": ("Chiller and DG placement", True, (2, 5)),
}

# predecessors per difficulty; ("A02", "lag") marks the grout-curing lag
NETWORKS: dict[int, dict[str, list[str]]] = {
    1: {
        "A01": [],
        "A02": ["A01"],
        "A03": ["A01"],
        "A04": ["A02"],
        "A05": ["A04"],
        "A06": ["A04"],
        "A08": ["A03", "A04"],
        "A10": ["A05", "A06", "A08"],
    },
    2: {
        "A01": [],
        "A02": ["A01"],
        "A03": ["A01"],
        "A04": ["A02"],
        "A05": ["A04"],
        "A06": ["A04"],
        "A07": ["A05", "A06"],
        "A08": ["A03", "A05"],
        "A09": ["A06", "A08"],
        "A10": ["A07", "A08"],
        "A11": ["A09", "A10"],
    },
    3: {
        "A01": [],
        "A02": ["A01"],
        "A03": ["A01"],
        "A12": ["A03"],
        "A04": ["A02"],
        "A05": ["A04"],
        "A06": ["A04"],
        "A07": ["A05", "A06", "A12"],
        "A08": ["A03", "A05"],
        "A09": ["A06", "A08"],
        "A10": ["A07", "A08"],
        "A11": ["A09", "A10"],
    },
}

Edge = tuple[str, str, int]  # predecessor, successor, lag hours


class Calendar:
    """Whole-hour calendar. Hour h counts from 00:00 on the handover date."""

    def __init__(self, start: dt.date, work: tuple[int, int], crane: tuple[int, int], gate: int, holiday: dt.date | None) -> None:
        self.start, self.work, self.crane, self.gate, self.holiday = start, work, crane, gate, holiday

    def open(self, h: int, crane: bool) -> bool:
        day, hr = divmod(h, 24)
        if h < 0:
            return False
        if self.holiday is not None and self.start + dt.timedelta(days=day) == self.holiday:
            return False
        if day == 0 and hr < self.gate:
            return False
        lo, hi = self.crane if crane else self.work
        return lo <= hr < hi

    def forward(self, earliest: int, dur: int, crane: bool) -> tuple[int, int]:
        h = max(0, earliest)
        while not self.open(h, crane):
            h += 1
        start, left = h, dur
        while True:
            if self.open(h, crane):
                left -= 1
                if left == 0:
                    return start, h + 1
            h += 1

    def backward(self, latest_finish: int, dur: int, crane: bool) -> int:
        h, left = latest_finish - 1, dur
        while True:
            if h < 0:
                return -1
            if self.open(h, crane):
                left -= 1
                if left == 0:
                    return h
            h -= 1

    def stamp(self, h: int) -> str:
        day, hr = divmod(h, 24)
        return f"{(self.start + dt.timedelta(days=day)).isoformat()}T{hr:02d}:00"


def _topo(acts: list[str], edges: list[Edge]) -> list[str] | None:
    indeg = {a: 0 for a in acts}
    for _, s, _ in edges:
        indeg[s] += 1
    order: list[str] = []
    ready = sorted(a for a in acts if indeg[a] == 0)
    while ready:
        a = ready.pop(0)
        order.append(a)
        for p, s, _ in edges:
            if p == a:
                indeg[s] -= 1
                if indeg[s] == 0:
                    ready.append(s)
                    ready.sort()
    return order if len(order) == len(acts) else None


def _cpm(durs: dict[str, int], cranes: set[str], edges: list[Edge], cal: Calendar) -> dict[str, Any] | None:
    acts = sorted(durs)
    order = _topo(acts, edges)
    if order is None:
        return None
    es: dict[str, int] = {}
    ef: dict[str, int] = {}
    for a in order:
        ready = max([ef[p] + lag for p, s, lag in edges if s == a], default=0)
        es[a], ef[a] = cal.forward(ready, durs[a], a in cranes)
    end = max(ef.values())
    ls: dict[str, int] = {}
    for a in reversed(order):
        lf = min([ls[s] - lag for p, s, lag in edges if p == a], default=end)
        ls[a] = cal.backward(lf, durs[a], a in cranes)
    return {"es": es, "ef": ef, "ls": ls, "end": end}


def schedule(durs: dict[str, int], cranes: set[str], edges: list[Edge], cal: Calendar) -> tuple[dict[str, Any], list[Edge]] | None:
    """Best schedule over all orders of the crane activities; None if the best order is not unique or the net has a cycle."""
    crane_acts = sorted(cranes)
    results: list[tuple[int, dict[str, Any], list[Edge]]] = []
    for perm in itertools.permutations(crane_acts):
        extra = [(perm[i], perm[i + 1], 0) for i in range(len(perm) - 1)]
        full = edges + [e for e in extra if not any(p == e[0] and s == e[1] for p, s, _ in edges)]
        res = _cpm(durs, cranes, full, cal)
        if res is not None:
            results.append((res["end"], res, full))
    if not results:
        return None
    results.sort(key=lambda r: r[0])
    if len(results) > 1 and results[0][0] == results[1][0]:
        return None
    return results[0][1], results[0][2]


def critical_chain(res: dict[str, Any], edges: list[Edge]) -> list[str] | None:
    """Zero-float activities ordered by start; None unless they form one unbroken chain from a start activity to the finish."""
    crit = sorted((a for a in res["es"] if res["ls"][a] == res["es"][a]), key=lambda a: (res["es"][a], a))
    if not crit:
        return None
    links = {(p, s) for p, s, _ in edges}
    if any(s == crit[0] for _, s, _ in edges) or res["ef"][crit[-1]] != res["end"]:
        return None
    for a, b in itertools.pairwise(crit):
        if (a, b) not in links:
            return None
    return crit


def _parse_hour(text: str) -> int:
    t = text.strip().lower()
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", t)
    if m:
        return int(m[1])
    m = re.fullmatch(r"(\d{1,2})\s*(am|pm)", t)
    if m:
        h = int(m[1]) % 12
        return h + (12 if m[2] == "pm" else 0)
    raise ValueError(f"unrecognised time {text!r}")


def _render_hour(rng: random.Random, h: int) -> str:
    if rng.random() < 0.5:
        return f"{h:02d}:00"
    suffix = "AM" if h < 12 else "PM"
    return f"{(h - 1) % 12 + 1} {suffix}"


class ProjectSchedule(Family):
    id = "project_schedule"
    title = "Dome and cooling installation schedule"
    category = "project planning"
    summary = "Compute earliest completion, critical path and latest starts for a calendar-constrained installation with late changes and a shared crane."

    # ------------------------------------------------------------------ generate
    def generate(self, rng: random.Random, difficulty: int) -> tuple[str, dict[str, str], dict[str, Any]]:
        for _ in range(2000):
            out = self._attempt(rng, difficulty)
            if out is not None:
                return out
        raise RuntimeError("could not generate a schedule with a unique critical path")

    def _attempt(self, rng: random.Random, difficulty: int):  # type: ignore[no-untyped-def]
        net = NETWORKS[difficulty]
        acts = sorted(net)
        durs = {a: rng.randint(*ACTIVITIES[a][2]) for a in acts}
        cranes = {a for a in acts if ACTIVITIES[a][1]}
        lag = rng.choice([8, 10, 12, 14, 16])
        edges: list[Edge] = [(p, a, lag if (p, a) == ("A02", "A04") else 0) for a in acts for p in net[a]]
        if difficulty >= 2 and rng.random() < 0.6:
            edges = [(p, s, rng.choice([4, 6]) if (p, s) == ("A06", "A09") else lag_) for p, s, lag_ in edges]

        start = dt.date(2027, 1, 4) + dt.timedelta(days=rng.randrange(300))
        work = rng.choice([(8, 20), (7, 19), (9, 21)])
        crane = (max(work[0], 9), min(work[1], 18))
        gate = rng.randint(work[0] + 2, 14)
        holiday = start + dt.timedelta(days=rng.randint(1, 2)) if difficulty >= 2 else None
        cal = Calendar(start, work, crane, gate, holiday)

        # late changes on WhatsApp
        changes: list[tuple[str, Any]] = []
        final = dict(durs)
        target = rng.choice([a for a in acts if a != "A01"])
        first_new = rng.choice([d for d in range(ACTIVITIES[target][2][0], ACTIVITIES[target][2][1] + 3) if d != durs[target]])
        changes.append(("dur", (target, first_new, durs[target])))
        final[target] = first_new
        if difficulty >= 2:
            ancestors = _ancestors(acts, edges)
            pairs = [
                (p, s)
                for p in acts
                for s in acts
                if p != s and p not in ancestors[s] and s not in ancestors[p] and not any(x == p and y == s for x, y, _ in edges)
            ]
            if not pairs:
                return None
            p, s = rng.choice(pairs)
            changes.append(("dep", (p, s)))
            edges = [*edges, (p, s, 0)]
        if difficulty == 3:
            second = rng.choice(
                [d for d in range(ACTIVITIES[target][2][0], ACTIVITIES[target][2][1] + 3) if d not in (first_new, durs[target])]
            )
            changes.append(("fix", (target, second)))
            final[target] = second

        sched = schedule(final, cranes, edges, cal)
        if sched is None:
            return None
        res, used_edges = sched
        crit = critical_chain(res, used_edges)
        if crit is None:
            return None
        non_crit = [a for a in acts if a not in crit]
        if len(non_crit) < 2:
            return None
        asked = sorted(rng.sample(non_crit, 2) if difficulty == 1 or rng.random() < 0.7 else [rng.choice(non_crit), rng.choice(crit)])
        if len(set(asked)) < 2:
            return None
        if any(res["ls"][a] < 0 for a in acts):
            return None

        venue = rng.choice(VENUES)
        files = {
            "activities.md": self._render_activities(rng, acts, durs, edges_without(edges, changes), venue),
            "calendar.md": self._render_calendar(rng, cal, venue, difficulty),
            "site_whatsapp.txt": self._render_changes(rng, start, changes),
            "schedule_rules.md": RULES.format(a=asked[0], b=asked[1], crane=CRANE_RULE if difficulty == 3 else ""),
        }
        truth = {
            "earliest_completion": cal.stamp(res["end"]),
            "critical_path": crit,
            "latest_start": {a: cal.stamp(res["ls"][a]) for a in asked},
            "schedule": {
                a: {"start": cal.stamp(res["es"][a]), "finish": cal.stamp(res["ef"][a]), "latest_start": cal.stamp(res["ls"][a])}
                for a in acts
            },
        }
        return PROMPT.format(a=asked[0], b=asked[1]), files, truth

    # ---------------------------------------------------------------- rendering
    @staticmethod
    def _render_activities(rng: random.Random, acts, durs, edges, venue) -> str:  # type: ignore[no-untyped-def]
        out = [
            f"# Activity list: dome tent + cooling at {venue}",
            "",
            "| ID | Activity | Duration | Depends on | Notes |",
            "|---|---|---|---|---|",
        ]
        for a in acts:
            name, crane, _ = ACTIVITIES[a]
            dur = rng.choice([f"{durs[a]} h", f"{durs[a]} hrs", f"{durs[a]} hours"])
            deps = []
            for p, s, lag in edges:
                if s != a:
                    continue
                if lag:
                    deps.append(rng.choice([f"{p} (+{lag} h curing)", f"{p} + {lag}h lag"]) if p == "A02" else f"{p} (+{lag} h drying)")
                else:
                    deps.append(p)
            notes = []
            if crane:
                notes.append("needs the crane")
            if a == "A04":
                notes.append("grout must cure before loading the base plates")
            out.append(f"| {a} | {name} | {dur} | {', '.join(deps) or '-'} | {'; '.join(notes)} |")
        return "\n".join(out) + "\n"

    @staticmethod
    def _render_calendar(rng: random.Random, cal: Calendar, venue: str, difficulty: int) -> str:
        lines = [
            f"# Site calendar: {venue}",
            "",
            f"- Site handover: {render_date(cal.start, rng)}. Gate opens at {_render_hour(rng, cal.gate)} on that day; nothing can start earlier.",
            f"- Working hours (all activities): {_render_hour(rng, cal.work[0])} to {_render_hour(rng, cal.work[1])}, every day.",
            f"- Crane hours: the crane may only work {_render_hour(rng, cal.crane[0])} to {_render_hour(rng, cal.crane[1])} (no night lifting).",
        ]
        if cal.holiday is not None:
            lines.append(f"- Holiday: {render_date(cal.holiday, rng)} (local festival), site closed all day.")
        if difficulty >= 2:
            lines.append("- Labour canteen timings do not affect the schedule.")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _render_changes(rng: random.Random, start: dt.date, changes) -> str:  # type: ignore[no-untyped-def]
        eng = person(rng)
        pm = person(rng)
        stamp = (start - dt.timedelta(days=1)).strftime("%d/%m/%y")
        msgs = [f"{pm}: Kal handover hai, sab team 7 baje tak site pe"]
        for kind, data in changes:
            if kind == "dur":
                a, new, old = data
                msgs.append(f"{eng}: {a} ({ACTIVITIES[a][0].lower()}) ab {new} ghante lagega, pehle {old} socha tha")
            elif kind == "dep":
                p, s = data
                msgs.append(f"{pm}: client bol raha hai {s} tab tak start nahi hoga jab tak {p} complete na ho jaye")
            else:
                a, new = data
                msgs.append(f"{eng}: sorry, {a} ke liye {new} ghante hi lagenge, upar wala galat tha")
        out = ['WhatsApp chat export: "Dome Site Team" group', ""]
        minute = 2
        for m in msgs:
            minute += rng.randint(3, 11)
            out.append(f"[{stamp}, 6:{minute:02d} PM] {m}")
        return "\n".join(out) + "\n"

    # ------------------------------------------------------------------ solve
    def solve(self, files: dict[str, str]) -> dict[str, Any]:
        durs: dict[str, int] = {}
        cranes: set[str] = set()
        edges: list[Edge] = []
        for line in files["activities.md"].splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) != 5 or not re.fullmatch(r"A\d\d", cells[0]):
                continue
            a = cells[0]
            durs[a] = int(re.match(r"(\d+)", cells[2])[1])  # type: ignore[index]
            if "crane" in cells[4].lower():
                cranes.add(a)
            for m in re.finditer(r"(A\d\d)(?:\s*\(?\s*\+\s*(\d+)\s*h)?", cells[3]):
                edges.append((m[1], a, int(m[2] or 0)))

        cal_text = files["calendar.md"]
        hand = re.search(r"Site handover: (.+?)\. Gate opens at (.+?) on that day", cal_text)
        work = re.search(r"Working hours \(all activities\): (.+?) to (.+?), every day", cal_text)
        crane = re.search(r"crane may only work (.+?) to (.+?) \(", cal_text)
        hol = re.search(r"Holiday: (.+?) \(", cal_text)
        assert hand and work and crane
        cal = Calendar(
            parse_date(hand[1]),
            (_parse_hour(work[1]), _parse_hour(work[2])),
            (_parse_hour(crane[1]), _parse_hour(crane[2])),
            _parse_hour(hand[2]),
            parse_date(hol[1]) if hol else None,
        )

        for line in files["site_whatsapp.txt"].splitlines():
            if not line.startswith("["):
                continue
            m = re.search(r"\b(A\d\d)\b.*?\b(\d+) ghante", line)
            if m:
                durs[m[1]] = int(m[2])
                continue
            m = re.search(r"(A\d\d) tab tak start nahi hoga jab tak (A\d\d)", line)
            if m:
                edges.append((m[2], m[1], 0))

        rules = files["schedule_rules.md"]
        asked = re.findall(r"latest start of \*\*(A\d\d)\*\* and \*\*(A\d\d)\*\*", rules)[0]
        sched = schedule(durs, cranes, edges, cal)
        assert sched is not None, "ambiguous crane order"
        res, used = sched
        crit = critical_chain(res, used)
        assert crit is not None, "critical activities do not form one chain"
        return {
            "earliest_completion": cal.stamp(res["end"]),
            "critical_path": crit,
            "latest_start": {a: cal.stamp(res["ls"][a]) for a in asked},
        }

    # ------------------------------------------------------------------ grade
    @safe_grade
    def grade(self, answer: Any, truth: dict[str, Any]) -> Grade:
        ans = as_dict(answer, "answer")
        checks: list[Check] = []
        got_end = _norm_stamp(ans.get("earliest_completion"))
        checks.append(
            Check(
                "earliest_completion",
                got_end == truth["earliest_completion"],
                f"expected {truth['earliest_completion']}, got {ans.get('earliest_completion')!r}",
                weight=2,
            )
        )

        want = truth["critical_path"]
        got = ans.get("critical_path")
        if isinstance(got, list) and [str(g).strip().upper() for g in got] == want:
            checks.append(Check("critical_path", True, "exact", weight=2))
        else:
            partial = set_check("critical_path", got, want, weight=2)
            checks.append(
                Check(
                    "critical_path",
                    False,
                    f"expected {want} in this order; {partial.detail}",
                    weight=2,
                    credit=0.5 * (partial.credit or 0.0),
                )
            )

        got_ls = ans.get("latest_start")
        got_ls = got_ls if isinstance(got_ls, dict) else {}
        for a, stamp in truth["latest_start"].items():
            value = _norm_stamp(got_ls.get(a))
            checks.append(Check(f"latest_start:{a}", value == stamp, f"expected {stamp}, got {got_ls.get(a)!r}"))
        return Grade(tuple(checks))


def _norm_stamp(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    m = re.fullmatch(r"\s*(\d{4}-\d{2}-\d{2})[T ](\d{1,2}):(\d{2})(?::00)?\s*", value)
    if not m:
        return None
    return f"{m[1]}T{int(m[2]):02d}:{m[3]}"


def _ancestors(acts: list[str], edges: list[Edge]) -> dict[str, set[str]]:
    preds: dict[str, set[str]] = {a: set() for a in acts}
    for p, s, _ in edges:
        preds[s].add(p)
    out: dict[str, set[str]] = {}

    def walk(a: str) -> set[str]:
        if a not in out:
            acc: set[str] = set()
            for p in preds[a]:
                acc |= {p} | walk(p)
            out[a] = acc
        return out[a]

    for a in acts:
        walk(a)
    return out


def edges_without(edges: list[Edge], changes) -> list[Edge]:  # type: ignore[no-untyped-def]
    """The planned network as written in activities.md, i.e. before any WhatsApp dependency was added."""
    added = {data for kind, data in changes if kind == "dep"}
    return [e for e in edges if (e[0], e[1]) not in added]


RULES = """# Scheduling rules

All times are whole hours on the site clock.

1. **Calendars.** An activity can only be worked during its window: the working hours, or the narrower crane hours for an
   activity that needs the crane. Nothing is worked before the gate opens on handover day, or on the holiday.
2. **No idling.** Once an activity has started it is worked in every open hour of its window until it is done. It pauses
   automatically when the window closes (overnight, holiday) and resumes at the next open hour.
3. **Links.** "Depends on" means finish-to-start: an activity may start only after all its predecessors have finished.
   A lag (e.g. `+12 h curing`) is clock time after the predecessor finishes and runs through nights and holidays.
4. **Earliest start** is the first open hour of the activity's window once all its links allow it. Everything starts as early as possible.
5. **Earliest completion** is the moment the last activity's final hour of work ends.
6. **Latest start** is the latest moment the activity could begin work (always an open hour of its window) and still let the
   project finish at the earliest completion, given the same links, lags and calendars for everything after it.
7. **Critical path**: the activities whose latest start equals their earliest start, listed in order of start time.
8. **Late changes** in the site WhatsApp group override the activity list; a later message overrides an earlier one about the same thing.
{crane}
The project manager wants the latest start of **{a}** and **{b}**.
"""

CRANE_RULE = """9. **One crane.** There is only one crane. Two activities that need the crane may not be in progress at the same time (an
   activity holds the crane from its start to its finish, including overnight pauses). Pick the crane order that gives the
   earliest completion; for latest starts and the critical path, treat that order as a finish-to-start link (no lag) from
   the first crane activity to the second.
"""

PROMPT = """# Task: schedule the dome and cooling installation

You are the site engineer. The activity list is in `activities.md`, the site calendar in `calendar.md`,
and late changes in the site WhatsApp group `site_whatsapp.txt`. The exact scheduling semantics are in
`schedule_rules.md`; follow them precisely.

Write `answer.json`:

```json
{{
  "earliest_completion": "2027-02-11T17:00",
  "critical_path": ["A01", "A02", "A04", "A05"],
  "latest_start": {{"{a}": "2027-02-10T09:00", "{b}": "2027-02-10T14:00"}}
}}
```

- Times are `YYYY-MM-DDTHH:MM` on the site clock.
- `critical_path` lists activity IDs in order of start.
- `latest_start` gives the latest start of {a} and {b}.
"""
