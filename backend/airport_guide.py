# SPDX-License-Identifier: AGPL-3.0-only
"""Arrival guide: the rider's way from the gate to the car, and where the driver waits.

Test mode only: every door, level and zone below is SAMPLE data, not real airport
signage. The guide says so on every screen. A real guide needs airport-approved
wayfinding data and review before it can replace this table.
"""

# (airport, terminal) -> the sample meeting spot. Riders and drivers see the same words.
SAMPLE_SPOTS = {
    ("IAH", "C"): {"door": "Sample door C-1", "level": "Arrivals level", "zone": "Sample rideshare zone C"},
    ("HOU", "Main"): {"door": "Sample door M-1", "level": "Arrivals level", "zone": "Sample rideshare zone M"},
}
FALLBACK = {"door": "the exit nearest your baggage claim", "level": "Arrivals level", "zone": "the rideshare pickup area"}


def guide(airport, terminal, international, walk_minutes):
    """Steps for the rider, a meeting spot for both, and a flag that it is sample data."""
    spot = SAMPLE_SPOTS.get((airport, terminal), FALLBACK)
    steps = ["Follow signs to baggage claim in terminal " + terminal]
    if international:
        steps.append("Clear passport control and customs first")
    steps += ["Your carousel number is on the arrivals board",
              "Leave through " + spot["door"] + " on the " + spot["level"].lower(),
              "Meet your driver at " + spot["zone"]]
    return {"sample": True, "steps": steps, "meet_at": spot["zone"] + " · " + spot["door"], "walk_minutes": walk_minutes}
