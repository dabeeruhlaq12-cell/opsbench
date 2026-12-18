from __future__ import annotations

import pytest

from opsbench.registry import FAMILIES
from opsbench.splits import PUBLIC_PER_FAMILY, make_instance

FAMILY_IDS = [f.id for f in FAMILIES]


@pytest.fixture(scope="session")
def public_instances():
    return [make_instance(fid, "public", i) for fid in FAMILY_IDS for i in range(PUBLIC_PER_FAMILY)]
