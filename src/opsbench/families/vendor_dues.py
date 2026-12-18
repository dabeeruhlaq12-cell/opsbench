"""Vendor dues: month-end settlement of labour and transport contractors.

Site supervisors report attendance in WhatsApp groups, in Hinglish, with
corrections sent later ("galti se 9 likha tha, 8 the"), second gangs reported
in a separate message, no-shows, and chatter that is not attendance at all.
The office has a rate card, a ledger of cash/UPI advances typed by hand (payee
names misspelt), and a dues policy (half day, night shift, Sunday/holiday
premium, no-show penalty, TDS). The agent must work out what is still owed to
each contractor for the month.
"""

from __future__ import annotations

import calendar
import csv
import datetime as dt
import io
import random
import re
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Any

from opsbench.core import Check, Family, Grade, GradeError, as_dict, money_check, safe_grade
from opsbench.fmt import parse_date, parse_inr, r0, r2, render_date, render_inr
from opsbench.names import FIRM_CORE, FIRM_PREFIX, FIRST_NAMES, VENUES

BUYER = "Meridian Event Services Pvt. Ltd."
TDS_RATE = 0.01
TDS_THRESHOLD = 30000
NIGHT_MULT = 1.5
HALF_MULT = 0.5
PREMIUM_MULT = 1.25

LABOUR_TRADES = ("Labour Contractors", "Labour Suppliers", "Manpower Services")
TRANSPORT_TRADES = ("Transport", "Tempo Service", "Logistics")
STOPWORDS = {
    "shree",
    "shri",
    "sri",
    "labour",
    "labor",
    "lab",
    "contractors",
    "contractor",
    "contr",
    "suppliers",
    "supplier",
    "manpower",
    "services",
    "service",
    "transport",
    "transports",
    "transporter",
    "tpt",
    "tempo",
    "logistics",
    "the",
}
NOISE_PAYEES = (
    ("Diesel - HP pump Ujjain road", "site generator diesel"),
    ("Chai nashta (site)", "staff tea"),
    ("Office rent", "monthly rent"),
    ("Electrician Pappu bhai", "wiring repair"),
    ("Courier charges", "documents to client"),
)
NOISE_CHAT = (
    "<Media omitted>",
    "ok sir",
    "Sir payment kab tak hoga?",
    "kal subah 7 baje tak gaadi bhej dena",
    "Sir 2 bande extra chahiye kal, bata dena",
    "theek hai",
    "Location bhejo please",
    "This message was deleted",
    "aaj baarish ki wajah se late start hua",
    "👍",
)
HOLIDAY_LABELS = ("Declared festival holiday", "Local holiday (collector order)", "Site holiday (festival)")


def _tds(gross: float) -> float:
    """TDS at 1% of gross, rounded half-up to the rupee, only above the threshold."""
    if gross <= TDS_THRESHOLD:
        return 0.0
    return float(r0(Decimal(str(gross)) * Decimal(str(TDS_RATE))))


# --------------------------------------------------------------------------- matching
def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[^a-z]+", text.lower()) if len(t) >= 3]


def match_payee(payee: str, contractors: list[str]) -> str | None:
    """Map a hand-typed payee name to a contractor, or ``None`` if it is not one.

    Each contractor is identified by the words of its name that no other contractor
    shares (ignoring generic words like "Labour" or "Transport"). The payee matches
    the contractor whose distinctive word it resembles most, if that resemblance is
    strong and clearly better than for any other contractor.
    """
    distinctive: dict[str, set[str]] = {}
    for name in contractors:
        others = {t for o in contractors if o != name for t in _tokens(o)}
        distinctive[name] = {t for t in _tokens(name) if t not in others and t not in STOPWORDS}
    scores = []
    for name in contractors:
        best = 0.0
        for tok in _tokens(payee):
            if tok in STOPWORDS:
                continue
            for d in distinctive[name]:
                best = max(best, SequenceMatcher(None, tok, d).ratio())
        scores.append((best, name))
    scores.sort(reverse=True)
    if not scores or scores[0][0] < 0.75:
        return None
    if len(scores) > 1 and scores[0][0] - scores[1][0] < 0.12:
        return None
    return scores[0][1]


def _typo_word(rng: random.Random, word: str) -> str:
    if len(word) < 4:
        return word
    i = rng.randrange(1, len(word) - 1)
    op = rng.choice(["double", "drop", "swap"])
    if op == "double":
        return word[: i + 1] + word[i] + word[i + 1 :]
    if op == "drop":
        return word[:i] + word[i + 1 :]
    return word[:i] + word[i + 1] + word[i] + word[i + 2 :]


def _typo_name(rng: random.Random, prefix: str, core: str, trade: str) -> str:
    if prefix == "Shree":
        prefix = rng.choice(["Shree", "Shri", "Sri", ""])
    elif rng.random() < 0.3:
        prefix = ""
    if rng.random() < 0.6:
        core = _typo_word(rng, core)
    trade_variants = {
        "Labour Contractors": ["Labour Contractor", "Labor Contractor", "Lab. Contr.", "Labour", ""],
        "Labour Suppliers": ["Labour Supplier", "Labor Suppliers", "Labour", ""],
        "Manpower Services": ["Manpower", "Manpower Service", ""],
        "Transport": ["Transports", "Transporter", "Tpt", ""],
        "Tempo Service": ["Tempo", "Tempo Services", ""],
        "Logistics": ["Logistic", "Logistics", ""],
    }
    trade = rng.choice(trade_variants[trade])
    text = " ".join(p for p in (prefix, core, trade) if p)
    return text.lower() if rng.random() < 0.25 else text


# --------------------------------------------------------------------------- family
class VendorDues(Family):
    id = "vendor_dues"
    title = "Month-end dues for labour and transport contractors"
    category = "vendor payments"
    summary = "Compute what is owed to each contractor from WhatsApp attendance, a rate card, advances and a dues policy."

    # ------------------------------------------------------------------ generate
    def generate(self, rng: random.Random, difficulty: int) -> tuple[str, dict[str, str], dict[str, Any]]:
        year = 2027
        month = rng.randint(1, 12)
        n_days = calendar.monthrange(year, month)[1]
        first = dt.date(year, month, 1)
        month_name = f"{calendar.month_name[month]} {year}"

        n_labour = {1: 2, 2: 2, 3: 3}[difficulty]
        n_transport = {1: 0, 2: 1, 3: 1}[difficulty]
        n_contr = n_labour + n_transport
        premium_on = difficulty >= 2
        penalty_rate = rng.choice([150, 200, 250]) if difficulty >= 2 else 0

        holidays: list[dt.date] = []
        if premium_on:
            weekdays = [first + dt.timedelta(days=k) for k in range(n_days) if (first + dt.timedelta(days=k)).weekday() != 6]
            holidays = sorted(rng.sample(weekdays, rng.randint(1, 2)))

        # Contractor names with distinct prefixes and cores; reject renderings a careful reader could not tell apart.
        cores = rng.sample(FIRM_CORE, n_contr)
        prefixes = rng.sample(FIRM_PREFIX, n_contr)
        contractors: list[dict[str, Any]] = []
        for k in range(n_contr):
            kind = "labour" if k < n_labour else "transport"
            trade = rng.choice(LABOUR_TRADES if kind == "labour" else TRANSPORT_TRADES)
            name = f"{prefixes[k]} {cores[k]} {trade}"
            rate = rng.randrange(600, 951, 50) if kind == "labour" else rng.randrange(1200, 3101, 100)
            contractors.append({"name": name, "prefix": prefixes[k], "core": cores[k], "trade": trade, "kind": kind, "rate": rate})
        rng.shuffle(contractors)
        names = [c["name"] for c in contractors]

        venues_pool = list(VENUES)
        files: dict[str, str] = {}
        truth_dues: dict[str, float] = {}
        breakdown: dict[str, dict[str, float]] = {}
        ledger_rows: list[tuple[dt.date, int, str, str, float, str]] = []

        for ci, c in enumerate(contractors):
            n_entries = {1: rng.randint(5, 7), 2: rng.randint(7, 10), 3: rng.randint(9, 13)}[difficulty]
            days = sorted(rng.sample(range(1, n_days + 1), n_entries))
            my_venues = rng.sample(venues_pool, 3)
            supervisor = f"{rng.choice(FIRST_NAMES)} ({'Supervisor' if c['kind'] == 'labour' else 'Driver'})"
            office = f"{rng.choice(FIRST_NAMES)} Meridian"
            messages: list[tuple[dt.datetime, str, str]] = []
            gross = 0.0
            noshow_heads = 0

            def stamp(day: dt.date, late: bool = False) -> dt.datetime:
                base = dt.datetime(day.year, day.month, day.day)
                if late or rng.random() < 0.35:
                    return base + dt.timedelta(days=1, hours=rng.randint(7, 10), minutes=rng.randrange(60))
                return base + dt.timedelta(hours=rng.randint(18, 22), minutes=rng.randrange(60))

            for day_no in days:
                day = dt.date(year, month, day_no)
                venue = rng.choice(my_venues)
                dtext = f"{day.day:02d}/{day.month:02d}"
                at = stamp(day)
                split = False
                if c["kind"] == "labour":
                    full = rng.randint(3, 14)
                    half = rng.choice([0, 0, 1, 2, 3])
                    night = rng.choice([0, 0, 0, 2, 3, 4]) if difficulty >= 2 or rng.random() < 0.3 else 0
                    shown = {"full": full, "half": half, "night": night}
                    corrected: str | None = None
                    split = difficulty >= 2 and full >= 6 and rng.random() < 0.25
                    if not split and rng.random() < {1: 0.12, 2: 0.2, 3: 0.25}[difficulty]:
                        corrected = rng.choice([f for f in ("full", "half", "night") if shown[f] > 0])
                        shown[corrected] = shown[corrected] + rng.choice([-2, -1, 1, 2])
                        if shown[corrected] < 1:
                            shown[corrected] = shown[corrected] + 3
                    if split:
                        f1 = rng.randint(2, full - 2)
                        messages.append((at, supervisor, self._day_line(rng, dtext, venue, f1, half)))
                        at2 = at + dt.timedelta(minutes=rng.randint(5, 90))
                        messages.append((at2, supervisor, self._extra_gang_line(rng, dtext, venue, full - f1)))
                    else:
                        messages.append((at, supervisor, self._day_line(rng, dtext, venue, shown["full"], shown["half"])))
                    if night or (corrected == "night"):
                        messages.append(
                            (at + dt.timedelta(minutes=rng.randint(1, 30)), supervisor, self._night_line(rng, dtext, venue, shown["night"]))
                        )
                    if corrected:
                        when = at + dt.timedelta(hours=rng.randint(2, 40))
                        messages.append(
                            (
                                when,
                                supervisor,
                                self._correction_line(
                                    rng, dtext, venue, corrected, shown[corrected], {"full": full, "half": half, "night": night}[corrected]
                                ),
                            )
                        )
                    mult = PREMIUM_MULT if premium_on and (day.weekday() == 6 or day in holidays) else 1.0
                    gross += c["rate"] * (full + HALF_MULT * half + NIGHT_MULT * night) * mult
                    if penalty_rate and rng.random() < 0.18:
                        heads = rng.randint(1, 3)
                        noshow_heads += heads
                        messages.append(
                            (at + dt.timedelta(minutes=rng.randint(31, 60)), supervisor, self._noshow_line(rng, dtext, venue, heads))
                        )
                else:
                    trips = rng.randint(1, 5)
                    shown_trips = trips
                    if rng.random() < 0.2:
                        shown_trips = trips + rng.choice([1, 2])
                        when = at + dt.timedelta(hours=rng.randint(2, 30))
                        messages.append((when, supervisor, self._correction_line(rng, dtext, venue, "trip", shown_trips, trips)))
                    messages.append((at, supervisor, self._trip_line(rng, dtext, venue, shown_trips)))
                    gross += c["rate"] * trips

            # Traps that must not count.
            if difficulty >= 3:
                prev_last = first - dt.timedelta(days=1)
                ptext = f"{prev_last.day:02d}/{prev_last.month:02d}"
                venue = rng.choice(my_venues)
                at = dt.datetime(year, month, 1, rng.randint(8, 10), rng.randrange(60))
                line = (
                    self._day_line(rng, ptext, venue, rng.randint(3, 9), 0)
                    if c["kind"] == "labour"
                    else self._trip_line(rng, ptext, venue, rng.randint(1, 3))
                )
                messages.append((at, supervisor, line))
                pay_day = rng.randint(2, n_days)
                messages.append(
                    (
                        dt.datetime(year, month, pay_day, 12, rng.randrange(60)),
                        supervisor,
                        f"{pay_day:02d}/{month:02d} ko payment chahiye sir, bahut din ho gaye",
                    )
                )
            for _ in range({1: 3, 2: 5, 3: 7}[difficulty]):
                day = dt.date(year, month, rng.randint(1, n_days))
                who = rng.choice([supervisor, office])
                messages.append(
                    (dt.datetime(day.year, day.month, day.day, rng.randint(7, 22), rng.randrange(60)), who, rng.choice(NOISE_CHAT))
                )

            messages.sort(key=lambda m: (m[0], m[1], m[2]))
            header = [
                f"{first.day:02d}/{first.month:02d}/{first.year % 100:02d}, 12:00 am - Messages and calls are end-to-end encrypted. No one outside of this chat can read or listen to them.",
            ]
            body = [self._wa(at, who, text) for at, who, text in messages]
            slug = re.sub(r"[^a-z0-9]+", "_", c["name"].lower()).strip("_")
            files[f"attendance/{slug}.txt"] = f"WhatsApp Chat with {c['name']} - site group\n" + "\n".join(header + body) + "\n"

            gross = r2(gross)
            penalty = r2(penalty_rate * noshow_heads) if c["kind"] == "labour" else 0.0
            tds = _tds(gross)

            # Advances paid during the month (hand-typed payee names).
            advances = 0.0
            n_adv = rng.randint(1, 2 if difficulty == 1 else 3)
            budget = gross * 0.6
            for _ in range(n_adv):
                amount = float(rng.randrange(500, max(1000, int(budget / n_adv)) + 1, 500))
                if advances + amount > budget:
                    continue
                advances += amount
                payee = self._payee_variant(rng, c, names)
                day = dt.date(year, month, rng.randint(1, n_days))
                mode = rng.choice(["Cash", "UPI", "UPI", "Cash"])
                remark = rng.choice(["advance", "adv. for labour", "kharcha advance", "advance (site)", "part payment"])
                ledger_rows.append((day, len(ledger_rows), payee, mode, amount, remark))
            if difficulty >= 2 and ci == 0:
                prev_day = first - dt.timedelta(days=rng.randint(1, 4))
                payee = self._payee_variant(rng, c, names)
                ledger_rows.append(
                    (
                        prev_day,
                        len(ledger_rows),
                        payee,
                        "UPI",
                        float(rng.randrange(2000, 20001, 500)),
                        f"{calendar.month_abbr[prev_day.month]} final settlement",
                    )
                )

            due = r2(gross - penalty - tds - advances)
            truth_dues[c["name"]] = due
            breakdown[c["name"]] = {"gross": gross, "penalty": penalty, "tds": tds, "advances": r2(advances), "due": due}

        noise_pool = [p for p in NOISE_PAYEES if match_payee(p[0], names) is None]
        for payee, remark in rng.sample(noise_pool, min(len(noise_pool), {1: 2, 2: 3, 3: 4}[difficulty])):
            day = dt.date(year, month, rng.randint(1, n_days))
            ledger_rows.append((day, len(ledger_rows), payee, rng.choice(["Cash", "UPI"]), float(rng.randrange(300, 6001, 50)), remark))

        ledger_rows.sort(key=lambda r: (r[0], r[1]))
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(["date", "paid_to", "mode", "amount", "remark"])
        for day, _, payee, mode, amount, remark in ledger_rows:
            writer.writerow([render_date(day, rng), payee, mode, render_inr(amount, rng), remark])
        files["advances_ledger.csv"] = buf.getvalue()
        files["rate_card.md"] = self._rate_card(rng, contractors, month_name, holidays)
        files["dues_policy.md"] = self._policy(difficulty, penalty_rate)

        total = r2(sum(truth_dues.values()))
        truth = {"dues": truth_dues, "total": total, "breakdown": breakdown}
        prompt = PROMPT.format(month=month_name, n=n_contr, example=names[0])
        return prompt, files, truth

    # ------------------------------------------------------------------ rendering helpers
    @staticmethod
    def _wa(at: dt.datetime, who: str, text: str) -> str:
        hour = at.hour % 12 or 12
        ampm = "am" if at.hour < 12 else "pm"
        return f"{at.day:02d}/{at.month:02d}/{at.year % 100:02d}, {hour}:{at.minute:02d} {ampm} - {who}: {text}"

    @staticmethod
    def _day_line(rng: random.Random, d: str, venue: str, full: int, half: int) -> str:
        style = rng.randrange(3)
        if style == 0:
            return f"{d} {venue} - {full} labour full day" + (f", {half} half day" if half else "")
        if style == 1:
            return f"{d} {venue} - full {full}" + (f", half {half}" if half else "")
        return f"{d} @ {venue}: {full} bande full day" + (f" + {half} half day" if half else "")

    @staticmethod
    def _extra_gang_line(rng: random.Random, d: str, venue: str, full: int) -> str:
        return rng.choice(
            [
                f"{d} {venue} - {full} labour full day (dusri gang, alag se)",
                f"{d} @ {venue}: aur {full} bande full day (second gang)",
            ]
        )

    @staticmethod
    def _night_line(rng: random.Random, d: str, venue: str, night: int) -> str:
        return rng.choice([f"{d} {venue} - night shift {night} bande", f"{d} @ {venue}: raat ki shift {night} log (night)"])

    @staticmethod
    def _noshow_line(rng: random.Random, d: str, venue: str, heads: int) -> str:
        return rng.choice([f"{d} {venue} - {heads} bande no-show", f"{d} @ {venue}: {heads} log nahi aaye (no-show)"])

    @staticmethod
    def _trip_line(rng: random.Random, d: str, venue: str, trips: int) -> str:
        return rng.choice([f"{d} {venue} - {trips} trip tempo", f"{d} @ {venue}: {trips} chakkar lage (trips)"])

    @staticmethod
    def _correction_line(rng: random.Random, d: str, venue: str, field: str, wrong: int, right: int) -> str:
        word = {"full": "full day", "half": "half day", "night": "night", "trip": "trip"}[field]
        return rng.choice(
            [
                f"correction {d} {venue}: galti se {wrong} {word} likha tha, {right} the",
                f"sorry sir, {d} {venue} me {word} {wrong} nahi {right} the",
            ]
        )

    @staticmethod
    def _payee_variant(rng: random.Random, c: dict[str, Any], names: list[str]) -> str:
        for _ in range(200):
            text = _typo_name(rng, c["prefix"], c["core"], c["trade"])
            if match_payee(text, names) == c["name"]:
                return text
        return c["name"]

    @staticmethod
    def _rate_card(rng: random.Random, contractors: list[dict[str, Any]], month_name: str, holidays: list[dt.date]) -> str:
        out = [
            "# Contractor rate card",
            "",
            f"Billing month: {month_name}",
            f"Principal: {BUYER}",
            "",
            "| Contractor | Type | Rate | Unit |",
            "|---|---|---|---|",
        ]
        for c in sorted(contractors, key=lambda c: c["name"]):
            unit = "per labour per full day" if c["kind"] == "labour" else "per trip"
            out.append(f"| {c['name']} | {c['kind']} | {render_inr(c['rate'], rng)} | {unit} |")
        if holidays:
            out += ["", "## Declared holidays this month", ""]
            for h in holidays:
                out.append(f"- {render_date(h, rng)} — {rng.choice(HOLIDAY_LABELS)}")
        return "\n".join(out) + "\n"

    @staticmethod
    def _policy(difficulty: int, penalty_rate: int) -> str:
        rules = [
            "# Contractor dues policy (Meridian Event Services)",
            "",
            "Dues are settled once a month per contractor. Work it out like this:",
            "",
            "1. **Attendance.** Only messages in the WhatsApp exports that start with a work date (`DD/MM`) followed by a venue",
            "   and a head count are attendance. The date written in the message is the work date; the timestamp is only when it was sent.",
            "   Only work dated inside the billing month counts. Anything else in the chat (questions, `ok`, media, payment requests) is not attendance.",
            "2. **Several messages for the same date and venue add up** (e.g. a second gang reported separately).",
            "3. **Corrections** (`correction ...`, `sorry sir ... nahi ... the`) replace the earlier figure for that date, venue and category",
            "   (full day / half day / night / trip) with the corrected figure.",
            "4. **Labour rates.** Full day = rate per labour. Half day = 50% of the rate. Night shift = 1.5x the rate, per labour.",
            "5. **Transport rates.** Rate per trip.",
        ]
        if difficulty >= 2:
            rules += [
                "6. **Sunday/holiday premium.** Labour work on a Sunday or on a declared holiday in `rate_card.md` is paid at 1.25x",
                "   (applies to full day, half day and night alike). Transport has no premium.",
                f"7. **No-show penalty.** Every labour head reported as `no-show` is deducted at ₹{penalty_rate} per head.",
            ]
        rules += [
            "",
            "**Gross earnings** = sum of all attendance amounts for the month (after any premium).",
            "",
            f"**TDS:** if gross earnings exceed ₹{TDS_THRESHOLD:,}, deduct TDS at 1% of gross earnings, rounded to the nearest rupee; otherwise no TDS.",
            "",
            "**Advances:** subtract every advance in `advances_ledger.csv` dated inside the billing month that was paid to the contractor.",
            "Payee names in the ledger were typed by hand and may be misspelt or abbreviated; match them to the contractor they clearly refer to.",
            "Ledger rows that are not payments to a contractor, or are dated outside the billing month, are ignored.",
            "",
            "**Amount due** = gross earnings − no-show penalties − TDS − advances (it may be negative if advances exceed earnings).",
            "Round each amount due to two decimals.",
        ]
        return "\n".join(rules) + "\n"

    # ------------------------------------------------------------------ solve
    def solve(self, files: dict[str, str]) -> dict[str, Any]:
        card = files["rate_card.md"]
        m = re.search(r"Billing month:\s*([A-Za-z]+)\s+(\d{4})", card)
        assert m, "billing month not found"
        month = list(calendar.month_name).index(m[1])
        year = int(m[2])
        contractors: dict[str, dict[str, Any]] = {}
        for line in card.splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) == 4 and cells[1] in ("labour", "transport"):
                contractors[cells[0]] = {"kind": cells[1], "rate": parse_inr(cells[2])}
        holidays = set()
        for hm in re.finditer(r"^- (.+?) —", card, re.MULTILINE):
            holidays.add(parse_date(hm[1]))
        policy = files["dues_policy.md"]
        premium_on = "Sunday/holiday premium" in policy
        pm = re.search(r"deducted at ₹(\d+) per head", policy)
        penalty_rate = int(pm[1]) if pm else 0

        names = list(contractors)
        gross: dict[str, float] = {}
        penalty: dict[str, float] = {}
        for path, text in files.items():
            if not path.startswith("attendance/"):
                continue
            hm = re.match(r"WhatsApp Chat with (.+) - site group", text)
            assert hm
            name = hm[1]
            info = contractors[name]
            counts: dict[tuple[dt.date, str, str], int] = {}
            corrections: list[tuple[dt.date, str, str, int]] = []
            heads = 0
            for raw in text.splitlines():
                wm = re.match(r"^\d{2}/\d{2}/\d{2}, \d{1,2}:\d{2} [ap]m - ([^:]+): (.*)$", raw)
                if not wm:
                    continue
                msg = wm[2].strip()
                if re.match(r"(?i)^(correction|sorry)\b", msg):
                    cm = re.search(r"(\d{1,2})/(\d{1,2})\s+(.+?)(?::|\s+me)\s+(.*)$", msg)
                    assert cm, msg
                    day = dt.date(year, int(cm[2]), int(cm[1]))
                    rest = cm[4]
                    field = next(f for f in ("full", "half", "night", "trip") if f in rest)
                    nums = [int(x) for x in re.findall(r"\d+", rest)]
                    corrections.append((day, cm[3].strip(), field, nums[-1]))
                    continue
                am = re.match(r"^(\d{1,2})/(\d{1,2})\s+(?:@\s+)?(.+?)(?:\s+-\s+|:\s+)(.*)$", msg)
                if not am:
                    continue
                rest = am[4]
                if int(am[2]) != month:
                    continue
                day = dt.date(year, month, int(am[1]))
                venue = am[3].strip()
                if "no-show" in rest:
                    heads += int(re.search(r"\d+", rest)[0])  # type: ignore[index]
                    continue
                found: dict[str, int] = {}
                if "night" in rest:
                    found["night"] = int(re.search(r"\d+", rest)[0])  # type: ignore[index]
                elif "trip" in rest:
                    found["trip"] = int(re.search(r"\d+", rest)[0])  # type: ignore[index]
                else:
                    fm = re.search(r"(\d+)\s+(?:labour\s+|bande\s+)?full|full\s+(\d+)", rest)
                    hm2 = re.search(r"(\d+)\s+half|half\s+(\d+)", rest)
                    if fm:
                        found["full"] = int(fm[1] or fm[2])
                    if hm2:
                        found["half"] = int(hm2[1] or hm2[2])
                if not found:
                    continue
                for f, v in found.items():
                    counts[(day, venue, f)] = counts.get((day, venue, f), 0) + v
            for day, venue, field, value in corrections:
                if day.month == month:
                    counts[(day, venue, field)] = value
            total = 0.0
            for (day, _venue, field), value in counts.items():
                if info["kind"] == "transport":
                    total += info["rate"] * value
                    continue
                mult = {"full": 1.0, "half": HALF_MULT, "night": NIGHT_MULT}[field]
                prem = PREMIUM_MULT if premium_on and (day.weekday() == 6 or day in holidays) else 1.0
                total += info["rate"] * value * mult * prem
            gross[name] = r2(total)
            penalty[name] = r2(penalty_rate * heads) if info["kind"] == "labour" else 0.0

        advances = dict.fromkeys(names, 0.0)
        for row in csv.DictReader(io.StringIO(files["advances_ledger.csv"])):
            day = parse_date(row["date"])
            if (day.year, day.month) != (year, month):
                continue
            who = match_payee(row["paid_to"], names)
            if who is not None:
                advances[who] += parse_inr(row["amount"])

        dues = {}
        for name in names:
            g = gross.get(name, 0.0)
            tds = _tds(g)
            dues[name] = r2(g - penalty.get(name, 0.0) - tds - advances[name])
        return {"dues": dues, "total": r2(sum(dues.values()))}

    # ------------------------------------------------------------------ grade
    @safe_grade
    def grade(self, answer: Any, truth: dict[str, Any]) -> Grade:
        ans = as_dict(answer, "answer")
        got = as_dict(ans.get("dues"), "dues")
        checks: list[Check] = []
        for name, want in truth["dues"].items():
            checks.append(money_check(f"dues:{name}", got.get(name), want))
        checks.append(money_check("total", ans.get("total"), truth["total"]))
        extra = sorted(set(got) - set(truth["dues"]))
        if extra:
            raise GradeError(f"answer names contractors that are not on the rate card: {extra}")
        return Grade(tuple(checks))


PROMPT = """# Task: month-end contractor dues ({month})

You handle vendor payments at Meridian Event Services. Settle the {n} labour/transport contractors for {month}.

Workspace:

- `attendance/*.txt` — WhatsApp exports of each contractor's site group (supervisors report attendance here, in Hinglish).
- `rate_card.md` — each contractor's rate, plus declared holidays if any.
- `advances_ledger.csv` — cash and UPI payments made by the office (typed by hand).
- `dues_policy.md` — how dues are computed. Follow it exactly.

Write `answer.json` with the amount still due to every contractor, keyed by the contractor's name **exactly as written in
`rate_card.md`**, and the sum of all dues as `total`. Amounts are in rupees as plain numbers (two decimals at most):

```json
{{
  "dues": {{
    "{example}": 48250.0
  }},
  "total": 48250.0
}}
```

Every contractor on the rate card must appear. Amounts are checked to within ₹1.
"""
