# SPDX-License-Identifier: AGPL-3.0-only
"""Local Houston map dataset (#243): reader, road router and vector tiles, all on this machine.

Built from an OpenStreetMap extract by scripts/build_houston_map.py and found at RIDEGURU_MAP_DATA_DIR.
Without it every caller gets an explicit UNAVAILABLE answer, never a made-up street, route or time.
Data © OpenStreetMap contributors, ODbL 1.0.
"""
from .dataset import Dataset, MapUnavailable, current

__all__ = ["Dataset", "MapUnavailable", "current"]
