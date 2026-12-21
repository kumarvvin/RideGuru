# SPDX-License-Identifier: AGPL-3.0-only
"""Comfort preferences a rider sets per trip: quiet ride, cabin temperature, luggage help, a pet, extra trunk space.

They are requests to the driver, shown on the invitation and the trip. They never change the price or who is
invited: a driver who can't meet one can decline or message the rider. Only known keys and values are accepted.
"""
from .app import Problem

CABIN = ("ANY", "COOL", "WARM")
FLAGS = ("quiet", "luggage_help", "pet", "extra_trunk")
FIELDS = set(FLAGS) | {"cabin"}


def parse(value):
    """Validated preferences, or None when nothing is asked for (keeps the plain ride shape)."""
    if value is None:
        return None
    if not isinstance(value, dict) or not set(value) <= FIELDS:
        raise Problem(400, "Comfort preferences: quiet, cabin, luggage_help, pet, extra_trunk")
    out = {}
    for flag in FLAGS:
        v = value.get(flag, False)
        if type(v) is not bool:
            raise Problem(400, f"Comfort preference {flag} must be true or false")
        if v:
            out[flag] = True
    cabin = value.get("cabin", "ANY")
    if cabin not in CABIN:
        raise Problem(400, "Cabin temperature must be ANY, COOL or WARM")
    if cabin != "ANY":
        out["cabin"] = cabin
    return out or None
