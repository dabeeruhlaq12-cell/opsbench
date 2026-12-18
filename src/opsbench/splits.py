"""Deterministic instance generation for the public and hidden splits.

Public instances are seeded from fixed strings, so anyone can regenerate them
byte for byte and compare against ``MANIFEST.public.sha256``.

Hidden instances are seeded from an HMAC of a secret that is not in this
repository. ``docs/HIDDEN_SPLIT.md`` publishes a SHA-256 commitment to the
secret and a digest of the hidden instances, so the maintainer can prove later
that the hidden set was fixed in advance and never changed.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import random
from collections.abc import Iterable, Iterator

from opsbench.core import Instance
from opsbench.registry import FAMILIES, get_family

VERSION = "v1"
PUBLIC_PER_FAMILY = 10
HIDDEN_PER_FAMILY = 20
SPLITS = ("public", "hidden")


def difficulty_for(index: int) -> int:
    """Instances cycle through difficulty 1, 2, 3."""
    return 1 + index % 3


def _seed_material(family: str, split: str, index: int, secret: bytes | None) -> str:
    label = f"opsbench:{VERSION}:{family}:{split}:{index}"
    if split == "public":
        return label
    if split == "hidden":
        if not secret:
            raise ValueError("the hidden split needs the maintainer's secret (--secret-file)")
        return hmac.new(secret, label.encode(), hashlib.sha256).hexdigest()
    raise ValueError(f"unknown split {split!r}")


def make_instance(family_id: str, split: str, index: int, secret: bytes | None = None) -> Instance:
    family = get_family(family_id)
    rng = random.Random(_seed_material(family_id, split, index, secret))
    difficulty = difficulty_for(index)
    prompt, files, truth = family.generate(rng, difficulty)
    return Instance(
        family=family_id,
        split=split,
        index=index,
        difficulty=difficulty,
        prompt=prompt,
        files=files,
        truth=truth,
    )


def iter_instances(
    split: str = "public",
    families: Iterable[str] | None = None,
    per_family: int | None = None,
    secret: bytes | None = None,
) -> Iterator[Instance]:
    count = per_family if per_family is not None else (PUBLIC_PER_FAMILY if split == "public" else HIDDEN_PER_FAMILY)
    for family_id in families or [f.id for f in FAMILIES]:
        for index in range(count):
            yield make_instance(family_id, split, index, secret)


def instance_digest(instance: Instance) -> str:
    payload = json.dumps(
        {"workspace": instance.workspace(), "truth": instance.truth},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def manifest(instances: Iterable[Instance]) -> tuple[list[tuple[str, str]], str]:
    """Per-instance digests and one digest over all of them."""
    rows = [(inst.instance_id, instance_digest(inst)) for inst in instances]
    total = hashlib.sha256("\n".join(f"{d}  {i}" for i, d in rows).encode()).hexdigest()
    return rows, total


def secret_commitment(secret: bytes) -> str:
    return hashlib.sha256(b"opsbench-hidden-secret:" + secret).hexdigest()
