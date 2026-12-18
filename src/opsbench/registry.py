"""The list of task families. Add a new family here after writing it."""

from __future__ import annotations

from opsbench.core import Family
from opsbench.families.bank_reconciliation import BankReconciliation
from opsbench.families.booking_decision import BookingDecision
from opsbench.families.crew_rostering import CrewRostering
from opsbench.families.dispatch_planning import DispatchPlanning
from opsbench.families.gst_audit import GstAudit
from opsbench.families.procurement_quotes import ProcurementQuotes
from opsbench.families.project_schedule import ProjectSchedule
from opsbench.families.rental_inventory import RentalInventory
from opsbench.families.three_way_match import ThreeWayMatch
from opsbench.families.vendor_dues import VendorDues

FAMILIES: tuple[Family, ...] = (
    ThreeWayMatch(),
    VendorDues(),
    RentalInventory(),
    BankReconciliation(),
    GstAudit(),
    ProcurementQuotes(),
    DispatchPlanning(),
    CrewRostering(),
    ProjectSchedule(),
    BookingDecision(),
)

_BY_ID = {f.id: f for f in FAMILIES}


def get_family(family_id: str) -> Family:
    try:
        return _BY_ID[family_id]
    except KeyError:
        known = ", ".join(sorted(_BY_ID))
        raise KeyError(f"unknown family {family_id!r}; known: {known}") from None
