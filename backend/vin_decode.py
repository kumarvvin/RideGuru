# SPDX-License-Identifier: AGPL-3.0-only
"""Look up a car from its VIN, so drivers pick from what the VIN says instead of typing.

Live: NHTSA vPIC (https://vpic.nhtsa.dot.gov/api/), free and keyless, set with
RIDEGURU_VIN_LOOKUP=nhtsa (the local servers default to it). Tests and offline runs use a
small table shaped like NHTSA's answer. SAMPLE VINs (1RGTEST…) are made up, so they are never
looked up: the driver chooses every detail, which keeps demos and tests free to try any car.
A lookup that can't be reached never blocks a driver: they choose from lists, and the
reviewer is told the VIN wasn't checked.
"""
import json
import os
import urllib.parse
import urllib.request
from datetime import date

NHTSA = "https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/{vin}?format=json"
TIMEOUT_S = 5
CACHE_MAX = 500
_cache = {}
YEAR_CODES = "ABCDEFGHJKLMNPRSTVWXY123456789"
SAMPLE_PREFIX = "1RGTEST0"

# Test lookups, keyed by the first 8 VIN characters (maker and model). Shaped like NHTSA's
# DecodeVinValues answer. Synthetic serials only; no real vehicle is stored here.
TEST_TABLE = {
    # As NHTSA answered for these patterns (checked live, December 2026).
    "5TDYRKEC": {"Make": "TOYOTA", "Model": "Sienna", "ModelYear": "2022", "BodyClass": "Minivan", "Doors": "5", "Seats": "",
                 "FuelTypePrimary": "Gasoline", "ElectrificationLevel": "HEV (Hybrid Electric Vehicle) - Level Unknown", "Trim": "XLE"},
    "7SAYGDED": {"Make": "TESLA", "Model": "Model Y", "ModelYear": "2025", "BodyClass": "Sport Utility Vehicle [SUV]/Multipurpose Vehicle [MPV]",
                 "Doors": "5", "Seats": "5", "FuelTypePrimary": "Electric", "ElectrificationLevel": "BEV (Battery Electric Vehicle)", "Trim": ""},
}

BODY_WORDS = (("convertible", "CONVERTIBLE"), ("cabriolet", "CONVERTIBLE"), ("coupe", "COUPE"), ("minivan", "MINIVAN"),
              ("pickup", "PICKUP"), ("wagon", "WAGON"), ("hatchback", "HATCHBACK"), ("sport utility", "SUV"),
              ("crossover", "SUV"), ("van", "VAN"), ("sedan", "SEDAN"))
# Passenger seats a driver may choose when the VIN doesn't say (the driver's seat not counted).
SEAT_CHOICES = {"SEDAN": [4], "HATCHBACK": [4], "WAGON": [4], "COUPE": [1, 2, 3], "CONVERTIBLE": [1, 2, 3],
                "SUV": [4, 6, 7], "MINIVAN": [6, 7], "PICKUP": [1, 2, 4], "VAN": [6, 7]}
LOCKABLE = ("make", "model", "model_year", "body", "doors", "passenger_seats", "fuel")


def mode():
    return os.getenv("RIDEGURU_VIN_LOOKUP", "test").lower()


def year_from_vin(vin, today=None):
    """Position 10 repeats every 30 years: take the latest year not after next year."""
    today = today or date.today()
    if len(vin) < 10 or vin[9] not in YEAR_CODES:
        return None
    year = 1980 + YEAR_CODES.index(vin[9])
    while year + 30 <= today.year + 1:
        year += 30
    return year


def _nhtsa(vin):
    req = urllib.request.Request(NHTSA.format(vin=urllib.parse.quote(vin)), headers={"User-Agent": "RideGuru/1 (VIN check)"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as res:
        rows = json.loads(res.read(200_000)).get("Results") or [{}]
    return rows[0]


def _raw(vin):
    """(source, NHTSA-shaped row) or (None, None) when no lookup could answer."""
    if mode() != "nhtsa":
        row = TEST_TABLE.get(vin[:8])
        return ("TEST", row) if row else (None, None)
    try:
        return "NHTSA", _nhtsa(vin)
    except Exception:  # offline, slow or refused: the driver chooses from lists
        return None, None


def _int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def decode(vin, today=None):
    """What the VIN says about the car. `locked` lists the fields the driver can't change."""
    today = today or date.today()
    if vin in _cache:
        return dict(_cache[vin])
    if vin.startswith(SAMPLE_PREFIX):
        return {"vin": vin, "found": False, "source": "SAMPLE", "make": None, "model": None, "model_year": year_from_vin(vin, today),
                "trim": None, "body": None, "doors": None, "passenger_seats": None, "seat_choices": [], "fuel": None, "locked": [],
                "note": "Sample VIN for testing: choose the car's details."}
    source, row = _raw(vin)
    out = {"vin": vin, "found": False, "source": source, "make": None, "model": None, "model_year": year_from_vin(vin, today),
           "trim": None, "body": None, "doors": None, "passenger_seats": None, "seat_choices": [], "fuel": None, "locked": [],
           "note": None}
    if row is None:
        out["note"] = "VIN lookup is unavailable right now. Choose the details; the co-op team checks them against the registration."
        return out   # not cached: try again next time
    make, model = (row.get("Make") or "").strip().upper(), (row.get("Model") or "").strip()
    if not make or not model:
        out["note"] = "This VIN wasn't found. Check it on the registration card or the dashboard by the windshield."
    else:
        body_class = (row.get("BodyClass") or "").lower()
        body = next((b for word, b in BODY_WORDS if word in body_class), None)
        seats = _int(row.get("Seats"))
        level, primary = (row.get("ElectrificationLevel") or "").upper(), (row.get("FuelTypePrimary") or "").lower()
        fuel = ("PLUG_IN_HYBRID" if "PHEV" in level else "EV" if "BEV" in level or primary == "electric"
                else "HYBRID" if "HEV" in level else "GAS" if primary else None)
        out.update(found=True, make=make, model=model, model_year=_int(row.get("ModelYear")) or out["model_year"],
                   trim=(row.get("Trim") or "").strip() or None, body=body, doors=_int(row.get("Doors")),
                   passenger_seats=seats - 1 if seats and seats > 1 else None, fuel=fuel)
        out["seat_choices"] = [out["passenger_seats"]] if out["passenger_seats"] else SEAT_CHOICES.get(body or "", [4, 5, 6, 7])
        out["locked"] = [k for k in LOCKABLE if out[k] is not None]
    if len(_cache) >= CACHE_MAX:
        _cache.clear()
    _cache[vin] = dict(out)
    return out
