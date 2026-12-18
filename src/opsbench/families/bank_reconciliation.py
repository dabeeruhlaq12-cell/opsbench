"""Bank reconciliation: cash book (bank column) vs the bank statement.

The accountant's cash book and the bank's statement start the month in
agreement and end it apart. Cheques issued late are not yet presented, the last
deposits are not yet credited, the bank has charged fees, paid interest and
received a customer's NEFT the office never booked, the bank has debited one
payment twice, and at higher difficulty the clerk has transposed digits while
typing an amount. References are buried in the bank's narration style
("NEFT CR-...", "CHQ PAID-...", "UPI/..."). The agent must classify every
reconciling item and arrive at matching adjusted balances.
"""

from __future__ import annotations

import calendar
import csv
import datetime as dt
import io
import random
import re
from typing import Any

from opsbench.core import Check, Family, Grade, as_dict, money_check, safe_grade, set_check
from opsbench.fmt import indian_group, parse_date, parse_inr, render_date, render_inr
from opsbench.names import EVENT_KINDS, FIRST_NAMES, SURNAMES, firm

BUYER = "Meridian Event Services Pvt. Ltd."
BANK = "Vindhya Sahakari Bank Ltd."
IFSC_PREFIXES = ("VSBK", "NRMB", "KSCB", "UJCB", "MLDB", "RVNB", "SGCB")
BOOK_STYLES = ("symbol", "plain", "inr_decimal")


def canon_ref(value: Any) -> str:
    """Normalise a reference: drop labels like 'Chq No.'/'UTR', keep letters and digits, drop leading zeros of numbers."""
    text = str(value).strip()
    text = re.sub(r"(?i)^(?:chq|cheque|utr|upi|slip|ref|txn)\b\.?\s*(?:no\b\.?|id\b|ref\b)?\s*[:#]?\s*", "", text)
    text = re.sub(r"[^A-Za-z0-9]", "", text).upper()
    if text.isdigit():
        text = text.lstrip("0") or "0"
    return text


def _money(paise: int) -> str:
    """Bank statement style: 1,23,456.78."""
    sign = "-" if paise < 0 else ""
    paise = abs(paise)
    return f"{sign}{indian_group(paise // 100)}.{paise % 100:02d}"


class BankReconciliation(Family):
    id = "bank_reconciliation"
    title = "Bank reconciliation statement"
    category = "accounting"
    summary = (
        "Reconcile the cash book's bank column with the bank statement: classify every reconciling item and compute adjusted balances."
    )

    # ------------------------------------------------------------------ generate
    def generate(self, rng: random.Random, difficulty: int) -> tuple[str, dict[str, str], dict[str, Any]]:
        year = 2027
        month = rng.randint(1, 12)
        n_days = calendar.monthrange(year, month)[1]
        first = dt.date(year, month, 1)
        last = dt.date(year, month, n_days)

        used: set[str] = set()

        def fresh(maker) -> str:  # type: ignore[no-untyped-def]
            while True:
                value = maker()
                if value not in used and canon_ref(value) not in used:
                    used.add(value)
                    used.add(canon_ref(value))
                    return value

        def utr() -> str:
            return fresh(lambda: f"{rng.choice(IFSC_PREFIXES)}N{year % 100}{rng.randint(1, 365):03d}{rng.randrange(10**7, 10**8)}")

        def rrn() -> str:
            return fresh(lambda: f"{rng.randint(7, 9)}{rng.randrange(10**10, 10**11)}")

        def ifsc() -> str:
            return f"{rng.choice(IFSC_PREFIXES)}0{rng.randrange(100000, 999999)}"

        cheque_seq = rng.randrange(4501, 4900)
        vendors = [firm(rng) for _ in range(12)]
        customers = [f"{rng.choice(FIRST_NAMES)} {s} ({rng.choice(EVENT_KINDS)})" for s in rng.sample(SURNAMES, 10)]

        def amount(lo: int, hi: int, paise: bool = True) -> int:
            rupees = rng.randint(lo, hi)
            return rupees * 100 + (rng.choice([0, 0, rng.randrange(1, 100)]) if paise else 0)

        n_normal = {1: 10, 2: 16, 3: 24}[difficulty]
        txs: list[dict[str, Any]] = []

        def add_tx(kind: str, book_day: dt.date, status: str) -> dict[str, Any]:
            tx: dict[str, Any] = {"kind": kind, "book_day": book_day, "status": status}
            if kind == "chq_out":
                nonlocal cheque_seq
                tx["ref"] = fresh(lambda: f"{cheque_seq:06d}")
                cheque_seq += rng.randint(1, 3)
                tx["party"] = rng.choice(vendors)
                tx["amt"] = amount(4000, 180000)
                tx["side"] = "payment"
            elif kind == "neft_out":
                tx["ref"] = utr()
                tx["party"] = rng.choice(vendors)
                tx["amt"] = amount(5000, 220000)
                tx["side"] = "payment"
            elif kind == "upi_out":
                tx["ref"] = rrn()
                tx["party"] = rng.choice(vendors)
                tx["amt"] = amount(300, 15000)
                tx["side"] = "payment"
            elif kind == "chq_in":
                tx["ref"] = fresh(lambda: f"{rng.randrange(100000, 999999)}")
                tx["party"] = rng.choice(customers)
                tx["amt"] = amount(15000, 350000)
                tx["side"] = "receipt"
                tx["drawee"] = rng.choice(IFSC_PREFIXES)
            elif kind == "neft_in":
                tx["ref"] = utr()
                tx["party"] = rng.choice(customers)
                tx["amt"] = amount(20000, 450000)
                tx["side"] = "receipt"
            elif kind == "cash_dep":
                tx["ref"] = fresh(lambda: f"{rng.randrange(10000, 99999)}")
                tx["party"] = "Cash deposited (counter)"
                tx["amt"] = amount(5000, 90000, paise=False)
                tx["side"] = "receipt"
            txs.append(tx)
            return tx

        lag = {"chq_out": (1, 5), "chq_in": (1, 3), "cash_dep": (0, 0), "neft_out": (0, 0), "neft_in": (0, 0), "upi_out": (0, 0)}
        kinds = ["chq_out", "chq_out", "neft_out", "neft_out", "upi_out", "chq_in", "neft_in", "neft_in", "cash_dep"]
        for _ in range(n_normal):
            kind = rng.choice(kinds)
            lo, hi = lag[kind]
            gap = rng.randint(lo, hi)
            book_day = first + dt.timedelta(days=rng.randrange(0, n_days - gap))
            tx = add_tx(kind, book_day, "cleared")
            tx["bank_day"] = book_day + dt.timedelta(days=gap)

        n_unpresented = {1: rng.randint(1, 2), 2: 2, 3: rng.randint(2, 3)}[difficulty]
        for _ in range(n_unpresented):
            add_tx("chq_out", last - dt.timedelta(days=rng.randint(0, 5)), "unpresented")
        n_transit = {1: 1, 2: rng.randint(1, 2), 3: 2}[difficulty]
        for _ in range(n_transit):
            add_tx(rng.choice(["chq_in", "chq_in", "cash_dep"]), last - dt.timedelta(days=rng.randint(0, 1)), "in_transit")

        # Cheques are written in date order, so cheque numbers rise with the cash book date.
        own = sorted((t for t in txs if t["kind"] == "chq_out"), key=lambda t: (t["book_day"], t["ref"]))
        for t, ref in zip(own, sorted(t["ref"] for t in own), strict=True):
            t["ref"] = ref

        # Transposition errors in the cash book (difficulty >= 2).
        errors: list[dict[str, Any]] = []
        candidates = [t for t in txs if t["status"] == "cleared" and t["kind"] in ("chq_out", "neft_out", "neft_in", "chq_in")]
        for tx in rng.sample(candidates, min(len(candidates), {1: 0, 2: 1, 3: 2}[difficulty])):
            digits = str(tx["amt"] // 100)
            spots = [i for i in range(len(digits) - 1) if digits[i] != digits[i + 1] and not (i == 0 and digits[1] == "0")]
            if not spots:
                continue
            i = rng.choice(spots)
            swapped = digits[:i] + digits[i + 1] + digits[i] + digits[i + 2 :]
            tx["book_amt"] = int(swapped) * 100 + tx["amt"] % 100
            errors.append(tx)
        for tx in txs:
            tx.setdefault("book_amt", tx["amt"])

        # ---------------------------------------------------------- bank lines
        bank: list[dict[str, Any]] = []  # day, order, narration, chq, dr, cr, tag

        def narr(tx: dict[str, Any]) -> tuple[str, str]:
            party = re.sub(r"[^A-Z ]", "", tx["party"].upper())[:22].strip()
            k = tx["kind"]
            if k == "chq_out":
                return rng.choice([f"CHQ PAID-{tx['ref']}-{party}", f"CLG DR-{tx['ref']}-{party}"]), tx["ref"]
            if k == "neft_out":
                return f"NEFT DR-{ifsc()}-{party}-{tx['ref']}", ""
            if k == "upi_out":
                vpa = re.sub(r"[^a-z]", "", party.lower())[:10] or "merchant"
                return f"UPI/{tx['ref']}/{party[:12].strip()}/{vpa}@ybl/Payment", ""
            if k == "chq_in":
                return f"CLG CR-{tx['ref']}-{tx['drawee']} BANK-{party}", tx["ref"]
            if k == "neft_in":
                return f"NEFT CR-{ifsc()}-{party}-{tx['ref']}", ""
            return f"CASH DEP-SLIP {tx['ref']}-SELF", ""

        for tx in txs:
            if tx["status"] != "cleared":
                continue
            text, chq = narr(tx)
            dr = tx["amt"] if tx["side"] == "payment" else 0
            cr = tx["amt"] if tx["side"] == "receipt" else 0
            bank.append({"day": tx["bank_day"], "order": rng.random(), "narr": text, "chq": chq, "dr": dr, "cr": cr, "tag": None})
            tx["bank_line"] = bank[-1]

        # Duplicate debit of one electronic payment.
        dup_pool = [
            t for t in txs if t["status"] == "cleared" and t["kind"] in ("neft_out", "upi_out") and t not in errors and t["bank_day"] < last
        ]
        duplicates = []
        if dup_pool:
            src = rng.choice(dup_pool)
            orig = src["bank_line"]
            dup = dict(orig)
            dup["day"] = orig["day"] + dt.timedelta(days=rng.randint(0, 1))
            dup["order"] = orig["order"] + 1.0 if dup["day"] == orig["day"] else rng.random()
            dup["tag"] = "duplicate"
            bank.append(dup)
            duplicates.append(dup)

        # Bank-only entries.
        bank_only = []
        charge_menu = [
            ("SMS ALERT CHGS QTR INCL GST", rng.choice([1770, 3540, 2360])),
            ("NEFT/RTGS CHGS INCL GST", rng.choice([590, 1180, 1770, 4720])),
            ("CHQ BOOK ISSUE CHGS", rng.choice([5900, 11800])),
            ("A/C MAINTENANCE CHGS", rng.choice([29500, 59000])),
        ]
        n_charges = {1: 1, 2: 2, 3: 2}[difficulty]
        for text, amt in rng.sample(charge_menu, n_charges):
            bank_only.append(
                {
                    "day": last - dt.timedelta(days=rng.randint(0, 3)),
                    "order": rng.random(),
                    "narr": text,
                    "chq": "",
                    "dr": amt,
                    "cr": 0,
                    "tag": "bank_only",
                }
            )
        if difficulty >= 2 or rng.random() < 0.5:
            amt = amount(400, 4500)
            bank_only.append(
                {
                    "day": last,
                    "order": rng.random(),
                    "narr": f"SWEEP FD INT CR-{first.strftime('%b%y').upper()}",
                    "chq": "",
                    "dr": 0,
                    "cr": amt,
                    "tag": "bank_only",
                }
            )
        if difficulty >= 2:
            party = re.sub(r"[^A-Z ]", "", rng.choice(customers).upper())[:22].strip()
            bank_only.append(
                {
                    "day": first + dt.timedelta(days=rng.randrange(n_days)),
                    "order": rng.random(),
                    "narr": f"NEFT CR-{ifsc()}-{party}-{utr()}",
                    "chq": "",
                    "dr": 0,
                    "cr": amount(20000, 250000),
                    "tag": "bank_only",
                }
            )
        if difficulty >= 3:
            lender = rng.choice(["SHAKTI FINSERV", "NARMADA CAPITAL", "UTSAV LEASING"])
            bank_only.append(
                {
                    "day": first + dt.timedelta(days=rng.randint(4, 9)),
                    "order": rng.random(),
                    "narr": f"NACH DR-{lender}-EMI-{rng.randrange(10**6, 10**7)}",
                    "chq": "",
                    "dr": amount(15000, 60000),
                    "cr": 0,
                    "tag": "bank_only",
                }
            )
        bank.extend(bank_only)

        bank.sort(key=lambda b: (b["day"], b["order"]))
        for line in bank:
            line["txn"] = fresh(lambda: f"S{rng.randrange(10**7, 10**8)}")

        # ---------------------------------------------------------- balances (in paise)
        book_rows = sorted(txs, key=lambda t: (t["book_day"], t["ref"]))
        min_running = 0
        running = 0
        for line in bank:
            running += line["cr"] - line["dr"]
            min_running = min(min_running, running)
        opening = rng.randrange(800000, 3000000) * 100 + rng.randrange(100) - min_running

        book_closing = (
            opening + sum(t["book_amt"] for t in txs if t["side"] == "receipt") - sum(t["book_amt"] for t in txs if t["side"] == "payment")
        )
        bank_closing = opening + sum(b["cr"] - b["dr"] for b in bank)
        correction = sum((t["amt"] - t["book_amt"]) * (1 if t["side"] == "receipt" else -1) for t in errors)
        adj_book = book_closing + sum(b["cr"] - b["dr"] for b in bank_only) + correction
        unpresented = [t for t in txs if t["status"] == "unpresented"]
        transit = [t for t in txs if t["status"] == "in_transit"]
        adj_bank = bank_closing + sum(t["amt"] for t in transit) - sum(t["amt"] for t in unpresented) + sum(d["dr"] for d in duplicates)
        assert adj_book == adj_bank, (adj_book, adj_bank)

        # ---------------------------------------------------------- render
        files: dict[str, str] = {}
        files["cash_book.csv"] = self._render_book(rng, book_rows, opening, first, difficulty)
        files["bank_statement.txt"] = self._render_bank(bank, opening, first, last)
        files["brs_policy.md"] = POLICY

        truth = {
            "unpresented_cheques": sorted(t["ref"] for t in unpresented),
            "deposits_in_transit": sorted(t["ref"] for t in transit),
            "bank_only_entries": sorted(b["txn"] for b in bank_only),
            "book_errors": sorted(({"ref": t["ref"], "correct_amount": t["amt"] / 100} for t in errors), key=lambda e: e["ref"]),
            "duplicate_bank_debits": sorted(d["txn"] for d in duplicates),
            "adjusted_book_balance": adj_book / 100,
            "adjusted_bank_balance": adj_bank / 100,
        }
        prompt = PROMPT.format(month=f"{calendar.month_name[month]} {year}")
        return prompt, files, truth

    @staticmethod
    def _render_book(rng: random.Random, rows: list[dict[str, Any]], opening: int, first: dt.date, difficulty: int) -> str:
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(["date", "vch_no", "particulars", "ref", "receipt", "payment"])
        w.writerow([render_date(first, rng), "", "Opening Balance b/d", "", render_inr(opening / 100, rng, rng.choice(BOOK_STYLES)), ""])
        for n, t in enumerate(rows, 1):
            k = t["kind"]
            if k in ("chq_out", "chq_in"):
                num = t["ref"]
                if difficulty >= 3 and k == "chq_out" and rng.random() < 0.5:
                    num = num.lstrip("0")
                ref = rng.choice([f"Chq {num}", f"Chq No. {num}", f"cheque {num}"])
            elif k in ("neft_out", "neft_in"):
                ref = rng.choice([f"UTR {t['ref']}", f"UTR: {t['ref']}", t["ref"]])
            elif k == "upi_out":
                ref = rng.choice([f"UPI {t['ref']}", f"UPI Ref {t['ref']}"])
            else:
                ref = rng.choice([f"Slip {t['ref']}", f"Slip No. {t['ref']}"])
            if t["side"] == "payment":
                particulars = rng.choice([f"To {t['party']}", f"{t['party']} - payment", f"Paid {t['party']}"])
                if k == "upi_out":
                    particulars += rng.choice([" (site exp.)", " (petty)", ""])
            elif k == "cash_dep":
                particulars = "Cash deposited in bank"
            else:
                particulars = rng.choice([f"By {t['party']}", f"Recd from {t['party']}", f"{t['party']} - advance"])
            amt = render_inr(t["book_amt"] / 100, rng, rng.choice(BOOK_STYLES))
            vch = f"{'BP' if t['side'] == 'payment' else 'BR'}/{n:03d}"
            w.writerow(
                [
                    render_date(t["book_day"], rng),
                    vch,
                    particulars,
                    ref,
                    amt if t["side"] == "receipt" else "",
                    amt if t["side"] == "payment" else "",
                ]
            )
        return buf.getvalue()

    @staticmethod
    def _render_bank(bank: list[dict[str, Any]], opening: int, first: dt.date, last: dt.date) -> str:
        out = [
            BANK.upper(),
            "STATEMENT OF ACCOUNT",
            f"A/c Name : {BUYER.upper()}",
            "A/c No   : XXXXXXXX4821        A/c Type: CURRENT",
            f"Period   : {first.strftime('%d/%m/%Y')} to {last.strftime('%d/%m/%Y')}",
            f"Opening Balance : {_money(opening)}",
            "",
            f"{'Date':<10} | {'Txn ID':<10} | {'Narration':<62} | {'Chq No':<6} | {'Withdrawal':>14} | {'Deposit':>14} | {'Balance':>16}",
            "-" * 152,
        ]
        running = opening
        for b in bank:
            running += b["cr"] - b["dr"]
            dr = _money(b["dr"]) if b["dr"] else ""
            cr = _money(b["cr"]) if b["cr"] else ""
            out.append(
                f"{b['day'].strftime('%d/%m/%Y'):<10} | {b['txn']:<10} | {b['narr']:<62} | {b['chq']:<6} | {dr:>14} | {cr:>14} | {_money(running):>16}"
            )
        out += [
            "-" * 152,
            f"Closing Balance : {_money(running)}",
            "",
            "** This is a computer generated statement and does not require signature **",
        ]
        return "\n".join(out) + "\n"

    # ------------------------------------------------------------------ solve
    def solve(self, files: dict[str, str]) -> dict[str, Any]:
        def paise(text: str) -> int:
            return round(parse_inr(text) * 100)

        book: list[dict[str, Any]] = []
        opening_book = 0
        for row in csv.DictReader(io.StringIO(files["cash_book.csv"])):
            if row["particulars"].lower().startswith("opening"):
                opening_book = paise(row["receipt"])
                continue
            side = "receipt" if row["receipt"].strip() else "payment"
            raw_ref = row["ref"].strip()
            book.append(
                {
                    "day": parse_date(row["date"]),
                    "raw_ref": raw_ref,
                    "ref": canon_ref(raw_ref),
                    "is_cheque": bool(re.match(r"(?i)(chq|cheque)\b", raw_ref)),
                    "side": side,
                    "amt": paise(row[side]),
                }
            )

        text = files["bank_statement.txt"]
        lines: list[dict[str, Any]] = []
        for raw in text.splitlines():
            cells = [c.strip() for c in raw.split("|")]
            if len(cells) != 7 or not re.fullmatch(r"\d{2}/\d{2}/\d{4}", cells[0]):
                continue
            tokens = {canon_ref(t) for t in re.split(r"[-/ :]+", cells[2]) if t}
            if cells[3]:
                tokens.add(canon_ref(cells[3]))
            lines.append(
                {
                    "txn": cells[1],
                    "tokens": tokens,
                    "dr": round(parse_inr(cells[4]) * 100) if cells[4] else 0,
                    "cr": round(parse_inr(cells[5]) * 100) if cells[5] else 0,
                    "used": False,
                }
            )
        closing_bank = round(parse_inr(re.search(r"Closing Balance\s*:\s*(\S+)", text)[1]) * 100)  # type: ignore[index]

        unpresented: list[str] = []
        transit: list[str] = []
        errors: list[dict[str, Any]] = []
        dupes: list[str] = []
        correction = 0
        dup_total = 0
        for entry in book:
            is_pay = entry["side"] == "payment"
            hits = [b for b in lines if not b["used"] and entry["ref"] in b["tokens"] and (b["dr"] if is_pay else b["cr"])]
            if not hits:
                ref = re.sub(r"(?i)^(?:chq|cheque|utr|upi|slip)\b\.?\s*(?:no\b\.?|ref\b)?\s*:?\s*", "", entry["raw_ref"])
                (unpresented if is_pay else transit).append(ref)
                continue
            match = hits[0]
            match["used"] = True
            bank_amt = match["dr"] if is_pay else match["cr"]
            if bank_amt != entry["amt"]:
                ref = re.sub(r"(?i)^(?:chq|cheque|utr|upi|slip)\b\.?\s*(?:no\b\.?|ref\b)?\s*:?\s*", "", entry["raw_ref"])
                errors.append({"ref": ref, "correct_amount": bank_amt / 100})
                correction += (bank_amt - entry["amt"]) * (-1 if is_pay else 1)
            for other in hits[1:]:
                if (other["dr"] if is_pay else other["cr"]) == bank_amt and is_pay:
                    other["used"] = True
                    dupes.append(other["txn"])
                    dup_total += bank_amt

        bank_only = [b for b in lines if not b["used"]]
        book_closing = opening_book + sum(e["amt"] if e["side"] == "receipt" else -e["amt"] for e in book)
        adj_book = book_closing + sum(b["cr"] - b["dr"] for b in bank_only) + correction
        unpresented_amt = sum(
            e["amt"] for e in book if e["side"] == "payment" and canon_ref(e["raw_ref"]) in {canon_ref(u) for u in unpresented}
        )
        transit_amt = sum(e["amt"] for e in book if e["side"] == "receipt" and canon_ref(e["raw_ref"]) in {canon_ref(t) for t in transit})
        adj_bank = closing_bank + transit_amt - unpresented_amt + dup_total
        return {
            "unpresented_cheques": sorted(unpresented),
            "deposits_in_transit": sorted(transit),
            "bank_only_entries": sorted(b["txn"] for b in bank_only),
            "book_errors": errors,
            "duplicate_bank_debits": sorted(dupes),
            "adjusted_book_balance": adj_book / 100,
            "adjusted_bank_balance": adj_bank / 100,
        }

    # ------------------------------------------------------------------ grade
    @safe_grade
    def grade(self, answer: Any, truth: dict[str, Any]) -> Grade:
        ans = as_dict(answer, "answer")
        checks: list[Check] = []

        def canon_list(value: Any) -> Any:
            return [canon_ref(v) for v in value] if isinstance(value, list) else value

        for field in ("unpresented_cheques", "deposits_in_transit", "bank_only_entries", "duplicate_bank_debits"):
            checks.append(set_check(field, canon_list(ans.get(field)), [canon_ref(v) for v in truth[field]]))

        got_errors = ans.get("book_errors")
        by_ref: dict[str, Any] = {}
        refs: Any = got_errors
        if isinstance(got_errors, list):
            refs = []
            for e in got_errors:
                if isinstance(e, dict) and "ref" in e:
                    refs.append(canon_ref(e["ref"]))
                    by_ref[canon_ref(e["ref"])] = e.get("correct_amount")
        checks.append(set_check("book_errors:refs", refs, [canon_ref(e["ref"]) for e in truth["book_errors"]]))
        for e in truth["book_errors"]:
            key = canon_ref(e["ref"])
            checks.append(money_check(f"book_errors:{e['ref']}:correct_amount", by_ref.get(key), e["correct_amount"], weight=0.5))

        checks.append(money_check("adjusted_book_balance", ans.get("adjusted_book_balance"), truth["adjusted_book_balance"]))
        checks.append(money_check("adjusted_bank_balance", ans.get("adjusted_bank_balance"), truth["adjusted_bank_balance"]))
        return Grade(tuple(checks))


POLICY = """# Bank reconciliation policy (Meridian Event Services)

`cash_book.csv` is the bank column of the company's cash book for the month (receipts increase the balance,
payments reduce it; the first row is the opening balance). `bank_statement.txt` is the bank's statement for the
same account and month. The opening balances agree.

**Matching.** A cash book entry and a bank line are the same transaction when the bank line carries the entry's
reference (cheque number, UTR, UPI reference or deposit slip number) somewhere in its narration or cheque column, on the
same side (payment = withdrawal, receipt = deposit). Cheque numbers are six digits; the clerk sometimes drops the
leading zeros.

**Reconciling items** — report references exactly as defined here:

| field | what it is | reference to report |
|---|---|---|
| `unpresented_cheques` | cheques issued and entered in the cash book but not yet debited by the bank | cheque number |
| `deposits_in_transit` | receipts entered in the cash book but not yet credited by the bank | cheque number or deposit slip number from the cash book |
| `bank_only_entries` | bank lines with no cash book entry: charges, interest, direct credits, auto-debits | bank Txn ID |
| `duplicate_bank_debits` | the bank debited the same payment twice (same reference, same amount); the **second** debit in statement order is the error | bank Txn ID of the second debit |
| `book_errors` | a matched transaction whose cash book amount differs from the bank's; the bank amount is correct (checked against the vouchers) | the cash book reference, plus `correct_amount` |

A duplicate debit is a bank error, not a bank-only entry: do not list it in both places.

**Adjusted balances** (both must come out equal):

- adjusted book balance = cash book closing balance + bank-only credits − bank-only debits + correction of book errors
  (a receipt recorded short is added back; a payment recorded short is deducted further, and vice versa)
- adjusted bank balance = bank closing balance + deposits in transit − unpresented cheques + duplicate debits
"""

PROMPT = """# Task: bank reconciliation statement ({month})

You are closing the books for {month}. Prepare the bank reconciliation for the company's current account using
`cash_book.csv` and `bank_statement.txt`, following `brs_policy.md`.

Write `answer.json` in this exact shape:

```json
{{
  "unpresented_cheques": ["004512"],
  "deposits_in_transit": ["338120"],
  "bank_only_entries": ["S81234567", "S81234601"],
  "book_errors": [{{"ref": "KSCBN27245123456789", "correct_amount": 45870.0}}],
  "duplicate_bank_debits": ["S81234590"],
  "adjusted_book_balance": 1234567.89,
  "adjusted_bank_balance": 1234567.89
}}
```

Lists may be empty. References follow the policy (cheque numbers may be written with or without leading zeros).
Amounts are in rupees as plain numbers and are checked to within ₹1.
"""
