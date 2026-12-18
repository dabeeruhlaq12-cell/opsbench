"""Invented names for businesses, people and places.

Every entity in OpsBench is fictional. Names are assembled from generic parts so
that no instance describes a real company, person or transaction.
"""

from __future__ import annotations

import random

FIRST_NAMES = (
    "Aarav",
    "Bhavesh",
    "Chetan",
    "Deepak",
    "Farhan",
    "Gaurav",
    "Hitesh",
    "Imran",
    "Jatin",
    "Kunal",
    "Lalit",
    "Manoj",
    "Naveen",
    "Omkar",
    "Pradeep",
    "Rakesh",
    "Sanjay",
    "Tarun",
    "Umesh",
    "Vikas",
    "Yogesh",
    "Zubair",
    "Pooja",
    "Neha",
    "Kavita",
    "Rekha",
    "Sunita",
    "Meena",
    "Shabnam",
    "Divya",
)
SURNAMES = (
    "Sharma",
    "Verma",
    "Patel",
    "Yadav",
    "Joshi",
    "Chouhan",
    "Khan",
    "Mishra",
    "Rathore",
    "Tiwari",
    "Solanki",
    "Pandey",
    "Malviya",
    "Qureshi",
    "Jain",
    "Agrawal",
    "Parmar",
    "Dubey",
    "Sen",
    "Gupta",
)
FIRM_PREFIX = (
    "Shree",
    "Jai",
    "New",
    "Royal",
    "Prime",
    "Maa",
    "Star",
    "Sai",
    "Om",
    "Classic",
    "National",
    "Delux",
)
FIRM_CORE = (
    "Ambika",
    "Krishna",
    "Balaji",
    "Shakti",
    "Vardhman",
    "Ganga",
    "Narmada",
    "Laxmi",
    "Mahalaxmi",
    "Sagar",
    "Vindhya",
    "Kailash",
    "Shivam",
    "Ankur",
    "Utsav",
    "Mangal",
)
FIRM_TRADE = (
    "Traders",
    "Enterprises",
    "Suppliers",
    "Hardware",
    "Steel Works",
    "Fabricators",
    "Transport",
    "Electricals",
    "Tent House",
    "Decorators",
    "Logistics",
    "Labour Contractors",
    "Agencies",
)
CITIES = (
    ("Indore", "MP", "23"),
    ("Bhopal", "MP", "23"),
    ("Dewas", "MP", "23"),
    ("Ratlam", "MP", "23"),
    ("Jaipur", "RJ", "08"),
    ("Kota", "RJ", "08"),
    ("Ahmedabad", "GJ", "24"),
    ("Vadodara", "GJ", "24"),
    ("Nagpur", "MH", "27"),
    ("Pune", "MH", "27"),
    ("Lucknow", "UP", "09"),
    ("Delhi", "DL", "07"),
)
VENUES = (
    "Lakeview Lawn",
    "Sunrise Garden",
    "Riverside Grounds",
    "Palm Court",
    "Mela Maidan",
    "Heritage Club",
    "Tulsi Banquet",
    "College Ground",
    "Exhibition Hall B",
    "Green Meadows",
    "Old Fort Ground",
    "Civic Centre",
)
EVENT_KINDS = ("Wedding", "Convocation", "Expo", "Sangeet", "Corporate Offsite", "Religious Gathering", "Sports Meet")


def person(rng: random.Random) -> str:
    return f"{rng.choice(FIRST_NAMES)} {rng.choice(SURNAMES)}"


def firm(rng: random.Random, trade: str | None = None) -> str:
    return f"{rng.choice(FIRM_PREFIX)} {rng.choice(FIRM_CORE)} {trade or rng.choice(FIRM_TRADE)}"


def unique(rng: random.Random, maker, count: int, **kwargs) -> list[str]:  # type: ignore[no-untyped-def]
    """Draw ``count`` distinct values from ``maker(rng, **kwargs)``."""
    seen: list[str] = []
    attempts = 0
    while len(seen) < count:
        value = maker(rng, **kwargs)
        attempts += 1
        if value not in seen:
            seen.append(value)
        if attempts > 10_000:
            raise RuntimeError("name pool exhausted")
    return seen


def gstin(rng: random.Random, state_code: str) -> str:
    """A syntactically plausible but invented GSTIN (no real checksum)."""
    letters = "ABCDEFGHJKLMNPQRSTUVWXYZ"
    pan = "".join(rng.choice(letters) for _ in range(5)) + f"{rng.randrange(10000):04d}" + rng.choice(letters)
    return f"{state_code}{pan}1Z{rng.choice('0123456789ABCDEF')}"
