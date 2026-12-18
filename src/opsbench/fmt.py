"""Rendering and parsing of the messy formats found in real Indian SMB paperwork.

Generators use the ``render_*`` helpers to write amounts and dates the way they
appear on invoices, challans and WhatsApp notes. Reference solvers use the
matching ``parse_*`` helpers. Agents never see this module; they must cope with
the formats on their own.
"""

from __future__ import annotations

import datetime as dt
import random
import re
from decimal import ROUND_HALF_UP, Decimal

# --------------------------------------------------------------------------
# Money
# --------------------------------------------------------------------------


def r2(value: float | Decimal) -> float:
    """Round half-up to two decimals, the way Indian invoices round paise."""
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def r0(value: float | Decimal) -> int:
    """Round half-up to whole rupees."""
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def indian_group(n: int) -> str:
    """12345678 -> '1,23,45,678' (Indian digit grouping)."""
    s = str(abs(n))
    if len(s) <= 3:
        out = s
    else:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        out = ",".join(parts) + "," + tail
    return ("-" if n < 0 else "") + out


INR_STYLES = ("symbol", "rs_slash", "inr_decimal", "lakh", "plain", "k")


def render_inr(amount: float, rng: random.Random | None = None, style: str | None = None) -> str:
    """Render a rupee amount in one of several real-world styles.

    ``lakh`` and ``k`` styles are only chosen when they represent the amount exactly.
    """
    amount = r2(amount)
    whole = int(amount)
    paise = round((amount - whole) * 100)
    if style is None:
        choices = ["symbol", "rs_slash", "inr_decimal", "plain"]
        if paise == 0 and whole % 1000 == 0 and whole >= 100000:
            choices.append("lakh")
        if paise == 0 and whole % 1000 == 0 and 1000 <= whole < 100000:
            choices.append("k")
        style = (rng or random.Random(0)).choice(choices)
    if style == "symbol":
        return f"₹{indian_group(whole)}" + (f".{paise:02d}" if paise else "")
    if style == "rs_slash":
        return f"Rs. {whole}" + (f".{paise:02d}" if paise else "") + "/-"
    if style == "inr_decimal":
        return f"INR {indian_group(whole)}.{paise:02d}"
    if style == "lakh":
        lakhs = Decimal(whole) / Decimal(100000)
        text = format(lakhs.normalize(), "f")
        return f"{text} lakh"
    if style == "k":
        return f"{whole // 1000}k"
    if style == "plain":
        return f"{whole}.{paise:02d}" if paise else str(whole)
    raise ValueError(f"unknown style {style}")


_LAKH = re.compile(r"^\s*([\d.]+)\s*(?:lakh|lac|lakhs|L)\s*$", re.IGNORECASE)
_K = re.compile(r"^\s*([\d.]+)\s*k\s*$", re.IGNORECASE)


def parse_inr(text: str) -> float:
    """Parse any style produced by :func:`render_inr` (and a few more)."""
    t = text.strip()
    m = _LAKH.match(t)
    if m:
        return r2(Decimal(m.group(1)) * 100000)
    m = _K.match(t)
    if m:
        return r2(Decimal(m.group(1)) * 1000)
    t = re.sub(r"(?i)^(inr|rs\.?|₹)\s*", "", t)
    t = t.replace("/-", "").replace(",", "").strip()
    return r2(Decimal(t))


# --------------------------------------------------------------------------
# Dates
# --------------------------------------------------------------------------

DATE_STYLES = ("dmy_slash", "dmy_dash_mon", "ordinal", "iso", "dmy_dot")


def _ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        return f"{n}th"
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }"


def render_date(d: dt.date, rng: random.Random | None = None, style: str | None = None) -> str:
    style = style or (rng or random.Random(0)).choice(DATE_STYLES)
    if style == "dmy_slash":
        return d.strftime("%d/%m/%Y")
    if style == "dmy_dash_mon":
        return d.strftime("%d-%b-%y")
    if style == "ordinal":
        return f"{_ordinal(d.day)} {d.strftime('%b %Y')}"
    if style == "iso":
        return d.isoformat()
    if style == "dmy_dot":
        return d.strftime("%d.%m.%y")
    raise ValueError(f"unknown style {style}")


_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def parse_date(text: str) -> dt.date:
    """Parse any style produced by :func:`render_date`. Day always comes before month."""
    t = text.strip()
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        return dt.date(int(m[1]), int(m[2]), int(m[3]))
    m = re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{2,4})", t)
    if m:
        year = int(m[3])
        year += 2000 if year < 100 else 0
        return dt.date(year, int(m[2]), int(m[1]))
    m = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?[ -]([A-Za-z]{3})[a-z]*[ -](\d{2,4})", t)
    if m:
        year = int(m[3])
        year += 2000 if year < 100 else 0
        return dt.date(year, _MONTHS[m[2].lower()], int(m[1]))
    raise ValueError(f"unrecognised date: {text!r}")


def iso(d: dt.date) -> str:
    return d.isoformat()
