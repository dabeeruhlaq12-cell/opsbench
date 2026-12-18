from __future__ import annotations

import datetime as dt
import random

import pytest

from opsbench.fmt import DATE_STYLES, INR_STYLES, indian_group, parse_date, parse_inr, r2, render_date, render_inr


@pytest.mark.parametrize(
    ("n", "text"),
    [(0, "0"), (999, "999"), (1000, "1,000"), (125000, "1,25,000"), (12345678, "1,23,45,678"), (-4500, "-4,500")],
)
def test_indian_grouping(n, text):
    assert indian_group(n) == text


def test_r2_rounds_half_up():
    assert r2(2.675) == 2.68  # binary float would give 2.67
    assert r2(0.005) == 0.01


@pytest.mark.parametrize("style", INR_STYLES)
def test_inr_round_trip(style):
    rng = random.Random(7)
    for _ in range(500):
        amount = rng.choice([rng.randrange(1, 10**7) * 1000, r2(rng.uniform(1, 5_00_000))])
        if style in ("lakh", "k") and (amount != int(amount) or int(amount) % 1000):
            continue
        if style == "k" and amount >= 100000:
            continue
        assert parse_inr(render_inr(amount, style=style)) == pytest.approx(amount, abs=0.001)


def test_inr_random_style_never_lossy():
    rng = random.Random(11)
    for _ in range(2000):
        amount = r2(rng.uniform(0, 3_00_00_000))
        assert parse_inr(render_inr(amount, rng)) == pytest.approx(amount, abs=0.001)


@pytest.mark.parametrize("style", DATE_STYLES)
def test_date_round_trip(style):
    day = dt.date(2026, 12, 1)
    for _ in range(400):
        assert parse_date(render_date(day, style=style)) == day
        day += dt.timedelta(days=1)


def test_parse_date_rejects_garbage():
    with pytest.raises(ValueError):
        parse_date("sometime next week")
