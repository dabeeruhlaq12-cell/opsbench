from __future__ import annotations

from pathlib import Path

import pytest

from opsbench.splits import iter_instances, make_instance, manifest, secret_commitment

ROOT = Path(__file__).resolve().parents[1]
SECRET = b"test-secret-not-the-real-one-0123456789abcdef"


def test_public_split_matches_committed_manifest(public_instances):
    expected = (ROOT / "MANIFEST.public.sha256").read_text().split()[0]
    _, total = manifest(public_instances)
    assert total == expected, "public instances changed; regenerate MANIFEST.public.sha256 and bump the version"


def test_public_split_has_100_unique_instances(public_instances):
    ids = [i.instance_id for i in public_instances]
    assert len(ids) == 100 == len(set(ids))
    assert {i.difficulty for i in public_instances} == {1, 2, 3}


def test_hidden_split_requires_secret():
    with pytest.raises(ValueError):
        make_instance("three_way_match", "hidden", 0)


def test_hidden_split_differs_from_public_and_depends_on_secret():
    pub = make_instance("vendor_dues", "public", 0)
    hid = make_instance("vendor_dues", "hidden", 0, SECRET)
    other = make_instance("vendor_dues", "hidden", 0, SECRET + b"!")
    assert pub.files != hid.files
    assert hid.files != other.files
    assert hid == make_instance("vendor_dues", "hidden", 0, SECRET)


def test_secret_commitment_is_stable():
    assert secret_commitment(SECRET) == secret_commitment(SECRET)
    assert secret_commitment(SECRET) != secret_commitment(SECRET + b"x")


def test_iter_instances_filters():
    insts = list(iter_instances("public", ["gst_audit"], per_family=2))
    assert [i.instance_id for i in insts] == ["gst_audit-public-000", "gst_audit-public-001"]
