# SPDX-License-Identifier: AGPL-3.0-only
"""Typical Houston traffic, for the rider's "about N min" only.

There is no live traffic feed (that needs a paid provider and a key the owner
would set up). Instead the drive time is stretched by the usual weekday rush
hours in Houston time. Prices never use this: fares come from the route's
distance and free-flow time on the public rate card, so a rider isn't charged
for a guess about traffic.
"""
from math import ceil
from zoneinfo import ZoneInfo

HOUSTON = ZoneInfo("America/Chicago")
POLICY = "rideguru-typical-traffic-v1"
# (first hour, last hour + 1, factor, label) on weekdays, Houston time.
WEEKDAY = ((6, 7, 1.15, "LIGHT"), (7, 9, 1.35, "HEAVY"), (9, 10, 1.15, "LIGHT"),
           (15, 16, 1.15, "LIGHT"), (16, 19, 1.4, "HEAVY"), (19, 20, 1.1, "LIGHT"))


def level(when):
    """(factor, "FREE" | "LIGHT" | "HEAVY") for a pickup time."""
    local = when.astimezone(HOUSTON)
    if local.weekday() < 5:
        for start, end, factor, label in WEEKDAY:
            if start <= local.hour < end:
                return factor, label
    return 1.0, "FREE"


def with_traffic(minutes, when):
    """Drive minutes stretched by typical traffic at that time, plus the level."""
    factor, label = level(when)
    return ceil(minutes * factor), label
