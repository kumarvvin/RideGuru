# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic cost-budget policy; not yet wired into any app/API client."""
from dataclasses import dataclass
from urllib.parse import urlencode

from .local_routing import POINTS


@dataclass(frozen=True)
class MapBudget:
    discover: bool
    pickup_tracking: bool
    route_refresh: bool
    ride_safety_only: bool
    external_navigation: bool


# Internal authoritative ride phases (not arbitrary UI input).
_BUDGET = {
    "AVAILABLE": MapBudget(True, False, False, False, False),
    "SEARCHING": MapBudget(True, False, True, False, False),
    "ASSIGNED": MapBudget(False, True, True, False, True),
    "IN_PROGRESS": MapBudget(False, False, False, True, True),
    "COMPLETED": MapBudget(False, False, False, False, False),
    "CANCELLED": MapBudget(False, False, False, False, False),
    "EXPIRED": MapBudget(False, False, False, False, False),
    "OFFLINE": MapBudget(False, False, False, False, False),
}


def map_budget(phase):
    """Unknown phase fails closed; do not disable safety for an unknown ride."""
    return (_BUDGET.get(phase, MapBudget(False, False, False, True, False))
            if isinstance(phase, str) else MapBudget(False, False, False, True, False))


def synthetic_navigation_url(*, phase, actor_role, authorized_stop, external_consent):
    """Pure URL builder for a catalog stop selected by trusted server.

    No network call or auto launch; only explicit driver opt-in. Production
    destination disclosure, native UI wiring and actor/ride authorization are
    separate gates. Unknown, noncatalog or unauthorized inputs return None.
    """
    if (actor_role != "driver" or external_consent is not True
            or not map_budget(phase).external_navigation
            or not isinstance(authorized_stop, str) or authorized_stop not in POINTS):
        return None
    lat, lon = POINTS[authorized_stop]
    return "https://www.google.com/maps/dir/?" + urlencode({
        "api": "1", "destination": f"{lat},{lon}", "travelmode": "driving",
        "dir_action": "navigate",
    })
