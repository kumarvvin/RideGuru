# SPDX-License-Identifier: AGPL-3.0-only
"""Driver vehicles: add a car, classify it, review it, keep it current.

A driver can keep several cars and drive one at a time. Each car goes through:

  SUBMITTED -> APPROVED | NEEDS_CHANGES | NOT_ELIGIBLE
  APPROVED  -> PAUSED (a document lapsed, the annual review is due, or a hold) -> APPROVED
  any       -> RETIRED (the driver removed it)

The server classifies every car from what the driver enters (year, make, body,
seats, doors, colours, interior, title) and proposes service classes. A reviewer
checks the photos and documents, measures luggage with seats occupied and approves
some or all of the proposed classes, never more. Only an approved, active car is
copied into the driver's eligibility profile (backend/eligibility.py), so dispatch
keeps failing closed exactly as before: an expired registration, insurance,
emissions test or annual review makes the car ineligible on its own.

Test mode only: VINs, plates, documents and photos are synthetic fixtures. No
registry, insurer, VIN decoder or recall service is called. Rules follow the
public Houston and Texas requirements researched in docs/VEHICLES.md and remain
a proposal until the operator, insurer and airport approve them.
"""
from copy import deepcopy
from datetime import date, timedelta
import re

from .app import Problem, dt, integer
from .eligibility import CLASS_RULES, CLEAN_FLAGS, VEHICLE_FLAGS
from .service_packages import PACKAGES
from . import vin_decode

MAX_AGE = max(rule[0] for rule in CLASS_RULES.values())   # the oldest any class accepts (12); Uber Houston allows 15
MIN_SEATS, MAX_SEATS = 4, 7        # passengers, not counting the driver; 8 people at most in the car
BODIES = ("SEDAN", "HATCHBACK", "WAGON", "SUV", "MINIVAN", "PICKUP", "COUPE", "CONVERTIBLE", "VAN")
INTERIORS = ("CLOTH", "LEATHER", "VEGAN_LEATHER")
FUELS = ("GAS", "HYBRID", "PLUG_IN_HYBRID", "EV")
TITLES = ("CLEAN", "SALVAGE", "REBUILT", "FLOOD")
COLOURS = ("BLACK", "WHITE", "SILVER", "GRAY", "BLUE", "RED", "GREEN", "BROWN", "BEIGE", "GOLD", "OTHER")
# Brands commonly accepted for black-car service. A reviewer still checks the model and trim.
LUXURY_MAKES = ("ACURA", "AUDI", "BMW", "CADILLAC", "GENESIS", "INFINITI", "JAGUAR", "LAND ROVER", "LEXUS",
                "LINCOLN", "MERCEDES-BENZ", "PORSCHE", "TESLA", "VOLVO")
# Texas: annual emissions test in these Houston-area counties before registration renews.
EMISSIONS_COUNTIES = ("HARRIS", "FORT BEND", "MONTGOMERY", "BRAZORIA", "GALVESTON")
ANNUAL = timedelta(days=365)
REMIND_DAYS = (30, 14, 7, 1)
CAR_ISSUES = ("NOT_CLEAN", "ODOR", "SMOKE", "DAMAGE", "DIFFERENT_CAR")
CLEAN_ISSUES = ("NOT_CLEAN", "ODOR", "SMOKE")
HOLD_REASONS = ("CLEANLINESS", "DAMAGE", "DIFFERENT_CAR", "DOCUMENTS", "OTHER")
PHOTO_FIXTURES = ("VALID_TEST_PHOTOS", "BLURRY_TEST_PHOTOS", "MISSING_TEST_PHOTOS")
# Luggage a reviewer expects before measuring, by body and passenger seats.
CARGO_GUESS = {"SEDAN": 3, "HATCHBACK": 3, "WAGON": 4, "COUPE": 1, "CONVERTIBLE": 1, "PICKUP": 3, "VAN": 6}
CLASS_NAMES = {"SEDAN": "Standard", "COMFORT": "Comfort", "XL": "XL", "SUV": "SUV", "PREMIUM": "Premium"}

_VIN_VALUES = {**{str(d): d for d in range(10)}, **dict(zip("ABCDEFGH", range(1, 9))),
               **dict(zip("JKLMN", range(1, 6))), "P": 7, "R": 9, **dict(zip("STUVWXYZ", range(2, 10)))}
_VIN_WEIGHTS = (8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2)
_YEAR_CODES = "ABCDEFGHJKLMNPRSTVWXY123456789"   # position 10, repeats every 30 years from 1980


def vin_check_digit(vin):
    total = sum(_VIN_VALUES[c] * w for c, w in zip(vin, _VIN_WEIGHTS))
    return "X" if total % 11 == 10 else str(total % 11)


def valid_vin(vin, model_year):
    """17 characters, no I, O or Q, a correct check digit, and a year code that matches the model year."""
    if not isinstance(vin, str) or not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", vin):
        return "VIN must be 17 letters and digits, without I, O or Q"
    if vin[8] != vin_check_digit(vin):
        return "VIN check digit doesn't match; check for a typo"
    code = _YEAR_CODES.index(vin[9]) if vin[9] in _YEAR_CODES else -1
    if code < 0 or (model_year - 1980) % 30 != code:
        return "VIN year code doesn't match the model year"
    return None


def sample_vin(model_year, serial=1, prefix="1RGTEST0", plant="H"):
    """A synthetic, well-formed VIN: a maker and model prefix (8 characters), a correct check
    digit and year code, and a made-up serial. For tests and the sample-car buttons only."""
    body = prefix + "0" + _YEAR_CODES[(model_year - 1980) % 30] + plant + f"{serial % 1000000:06d}"
    return body[:8] + vin_check_digit(body) + body[9:]


def _bags(v):
    if v["body"] in ("SUV", "MINIVAN"):
        return 6 if v["passenger_seats"] >= 6 else 4
    return CARGO_GUESS.get(v["body"], 3)


def classify(v, today, measured_bags=None):
    """measured_bags: the reviewer's count (the most bags that fit), which replaces the guess."""
    """Proposed classes and service tiers from the car's details, with plain reasons for what it can't do."""
    age = max(0, today.year - v["model_year"])
    blockers = []
    if age > MAX_AGE:
        blockers.append(f"Older than {MAX_AGE} years: {today.year - MAX_AGE} or newer is needed")
    if v["doors"] < 4:
        blockers.append("Needs 4 doors")
    if v["passenger_seats"] < MIN_SEATS:
        blockers.append("Needs seat belts for 4 passengers besides the driver")
    if v["passenger_seats"] > MAX_SEATS:
        blockers.append("At most 7 passengers besides the driver (8 people in the car)")
    if v["title"] != "CLEAN":
        blockers.append("Salvage, rebuilt or flood titles aren't accepted")
    if v["commercial_markings"]:
        blockers.append("No taxi or commercial markings")
    if v["body"] in ("COUPE", "CONVERTIBLE"):
        blockers.append("Coupes and convertibles aren't accepted")
    if blockers:
        return {"classes": [], "tiers": [], "not_eligible": blockers, "upgrades": [], "bags_estimate": 0}
    bags, seats = (_bags(v) if measured_bags is None else measured_bags), v["passenger_seats"]
    fits = lambda c: age <= CLASS_RULES[c][0] and seats >= CLASS_RULES[c][1] and bags >= CLASS_RULES[c][2]
    classes, upgrades = [], []
    for name in CLASS_RULES:
        ok = fits(name)
        if name == "COMFORT":
            ok = ok and v["body"] != "PICKUP"
        if name == "SUV":
            ok = ok and v["body"] in ("SUV", "MINIVAN", "VAN")
        if name == "PREMIUM":
            ok = (ok and v["make"] in LUXURY_MAKES and v["exterior_color"] == "BLACK" and v["interior_color"] == "BLACK"
                  and v["interior"] in ("LEATHER", "VEGAN_LEATHER") and v["body"] in ("SEDAN", "SUV"))
        (classes if ok else upgrades).append(name)
    hints = {
        "SEDAN": f"Standard: {today.year - CLASS_RULES['SEDAN'][0]} or newer",
        "COMFORT": f"Comfort: {today.year - CLASS_RULES['COMFORT'][0]} or newer, room for 4 bags, roomy back seat",
        "XL": "XL: 6 or more passenger seats",
        "SUV": f"SUV: an SUV or minivan, {today.year - CLASS_RULES['SUV'][0]} or newer, 6 seats and 6 bags",
        "PREMIUM": f"Premium: a {today.year - CLASS_RULES['PREMIUM'][0]} or newer luxury model, black outside, black leather inside",
    }
    tiers = [t for t, p in PACKAGES.items() if set(p.vehicles) & set(classes)]
    return {"classes": classes, "tiers": tiers, "not_eligible": [] if classes else ["No class fits; see what each needs"],
            "upgrades": [hints[c] for c in upgrades], "bags_estimate": bags}


def _date(value, label):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise Problem(400, label + " must be YYYY-MM-DD")


CAR_FIELDS = ("vin", "plate", "plate_state", "county", "make", "model", "model_year", "body", "doors", "passenger_seats",
              "exterior_color", "interior_color", "interior", "fuel", "title", "commercial_markings", "wheelchair_ramp")
DOC_FIELDS = ("registration_until", "insurance_until", "emissions_until")


def parse_car(body, today, lookup=None):
    """Validate a car's details. What the VIN lookup knows replaces what the driver sent.
    Raises 400 with a plain message."""
    if not isinstance(body, dict):
        raise Problem(400, "Car details required")
    vin = body.get("vin")
    vin = vin.strip().upper() if isinstance(vin, str) else vin
    if not isinstance(vin, str) or not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", vin):
        raise Problem(400, "VIN must be 17 letters and digits, without I, O or Q")
    found = (lookup or vin_decode.decode)(vin, today)
    if found["source"] in ("NHTSA", "TEST") and not found["found"]:
        raise Problem(400, found["note"])
    body = {**body, **{k: found[k] for k in found["locked"]}}
    car = {}
    year = integer(body.get("model_year"), 1980, today.year + 1, "model year")
    car["model_year"] = year
    problem = valid_vin(vin, year)
    if problem:
        raise Problem(400, problem)
    car["vin"] = vin
    car["vin_source"] = found["source"] if found["found"] else ("SAMPLE" if found["source"] == "SAMPLE" else "DRIVER")
    car["trim"] = found["trim"]
    plate = body.get("plate")
    if not isinstance(plate, str) or not re.fullmatch(r"[A-Z0-9 -]{2,8}", plate.strip().upper()):
        raise Problem(400, "Plate is 2 to 8 letters and digits")
    car["plate"] = plate.strip().upper()
    if body.get("plate_state") != "TX":
        raise Problem(400, "Texas plates only for the Houston pilot")
    car["plate_state"] = "TX"
    county = body.get("county")
    if not isinstance(county, str) or not 2 <= len(county.strip()) <= 30:
        raise Problem(400, "County of registration required")
    car["county"] = county.strip().upper()
    for key, n in (("make", 30), ("model", 40)):
        value = body.get(key)
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= n or not re.fullmatch(r"[A-Za-z0-9 .\-/&+'()]+", value.strip()):
            raise Problem(400, key.capitalize() + " required: letters, digits, spaces")
        car[key] = value.strip().upper() if key == "make" else value.strip()
    for key, options in (("body", BODIES), ("exterior_color", COLOURS), ("interior_color", COLOURS),
                         ("interior", INTERIORS), ("fuel", FUELS), ("title", TITLES)):
        if body.get(key) not in options:
            raise Problem(400, "Choose " + key.replace("_", " ") + ": " + ", ".join(options))
        car[key] = body[key]
    car["doors"] = integer(body.get("doors"), 2, 5, "doors")
    car["passenger_seats"] = integer(body.get("passenger_seats"), 1, 14, "passenger seats")
    for key in ("commercial_markings", "wheelchair_ramp"):
        if type(body.get(key)) is not bool:
            raise Problem(400, key.replace("_", " ").capitalize() + " must be true or false")
        car[key] = body[key]
    return car


def parse_documents(body, car, today):
    docs = {}
    for key in DOC_FIELDS:
        value = body.get(key)
        if key == "emissions_until" and value is None and car["county"] not in EMISSIONS_COUNTIES:
            docs[key] = None
            continue
        day = _date(value, key.replace("_", " ").capitalize())
        if day <= today:
            raise Problem(400, key.replace("_until", "").capitalize() + " has already expired")
        if key == "registration_until" and day > today + timedelta(days=400):
            raise Problem(400, "Texas registration lasts a year: the date is too far out")
        docs[key] = day.isoformat()
    fixture = body.get("photos")
    if fixture not in PHOTO_FIXTURES:
        raise Problem(400, "Photos required: front, back, both sides, inside and the trunk (test fixture)")
    docs["photos"] = fixture
    return docs


# Demo fixture cars: common models so the rider's driver card reads like a real one.
# Synthetic records only (the VIN is a sample VIN and the plate a TEST plate).
FIXTURE_MODELS = {"SEDAN": [("Toyota", "Camry"), ("Honda", "Accord"), ("Hyundai", "Sonata")],
                  "LARGE": [("Toyota", "Highlander"), ("Honda", "Pilot"), ("Kia", "Telluride")],
                  "PREMIUM": [("Lexus", "ES"), ("Mercedes-Benz", "E-Class"), ("BMW", "5 Series")]}
FIXTURE_COLORS = ["GRAY", "WHITE", "BLACK", "BLUE", "SILVER"]


def _fixture_model(pv, n):
    kind = "PREMIUM" if "PREMIUM" in pv.get("approved_classes", []) else "LARGE" if pv.get("passenger_seats", 4) >= 6 else "SEDAN"
    choices = FIXTURE_MODELS[kind]
    make, model = choices[n % len(choices)]
    return {"make": make, "model": model}


class DriverVehicles:
    def _once(self, uid, subject, action, body, operation):
        """Replay a request_id with the same body; refuse it with a different one."""
        from .community_market import request_id  # community_market imports this module
        if not isinstance(body, dict) or "request_id" not in body:
            raise Problem(400, "request_id required")
        key = (uid, subject, action, request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            if prior[0] != body:
                raise Problem(409, "Request ID reused with different details")
            return tuple(deepcopy(prior[1]))
        self._admit_action(uid, action)
        code, value = operation()
        self._action_keys[key] = (deepcopy(body), [code, deepcopy(value)])
        return code, value

    """Mixin for CommunityMarket. Persisted in self._vehicles (one row per car)."""

    def _car_view(self, v):
        view = deepcopy(v)
        view["class_names"] = [CLASS_NAMES[c] for c in (v.get("approved_classes") or v["proposed"]["classes"])]
        view["due"] = self._car_due(v)
        return view

    def _car_due(self, v):
        """The dates that keep this car on the road, soonest first."""
        if v["status"] in ("SUBMITTED", "NEEDS_CHANGES", "NOT_ELIGIBLE", "RETIRED"):
            return []
        rows = [("REGISTRATION", v["documents"]["registration_until"]), ("INSURANCE", v["documents"]["insurance_until"]),
                ("ANNUAL_REVIEW", v.get("annual_review_until"))]
        if v["documents"].get("emissions_until"):
            rows.append(("EMISSIONS", v["documents"]["emissions_until"]))
        return sorted(({"what": k, "until": d} for k, d in rows if d), key=lambda r: r["until"])

    def _cars_of(self, driver):
        self._seed_profile_car(driver)
        return sorted((v for v in self._vehicles.values() if v["driver"] == driver and v["status"] != "RETIRED"),
                      key=lambda v: (not v["active"], v["created_at"]))

    def _seed_profile_car(self, driver):
        """A driver approved before the garage existed already drives a reviewed test car: show it."""
        p = self._profiles.get(driver)
        if not p or any(v["driver"] == driver for v in self._vehicles.values()):
            return
        pv, now = p["vehicle"], self.clock()
        year = int(pv.get("model_year", now.year - 2))
        until = lambda key: (pv.get(key) or now.isoformat())[:10]
        car = {"vin": sample_vin(year, len(self._vehicles) + 1), "plate": "TEST" + f"{len(self._vehicles) + 1:03d}",
               "plate_state": "TX", "county": "HARRIS", **_fixture_model(pv, len(self._vehicles)), "model_year": year,
               "body": "SUV" if pv.get("passenger_seats", 4) >= 6 else "SEDAN", "doors": pv.get("doors", 4),
               "passenger_seats": pv.get("passenger_seats", 4), "exterior_color": "BLACK" if "PREMIUM" in pv.get("approved_classes", []) else FIXTURE_COLORS[len(self._vehicles) % len(FIXTURE_COLORS)], "interior_color": "BLACK",
               "interior": "LEATHER" if "PREMIUM" in pv.get("approved_classes", []) else "CLOTH", "fuel": "HYBRID", "title": "CLEAN", "commercial_markings": False,
               "wheelchair_ramp": bool(pv.get("test_wheelchair_accessible")), "vin_source": "SAMPLE", "trim": None}
        vid = f"car-{len(self._vehicles) + 1:06d}"
        self._vehicles[vid] = {
            "id": vid, "driver": driver, "status": "APPROVED", "active": True, "version": 1, "synthetic": True,
            "car": car, "proposed": classify(car, now.date(), max(pv.get("bags_by_occupied_seats", {}).values(), default=None)),
            "documents": {"registration_until": until("registration_until"), "insurance_until": until("insurance_until"),
                          "emissions_until": until("registration_until"), "photos": "VALID_TEST_PHOTOS"},
            "approved_classes": list(pv.get("approved_classes", ["SEDAN"])),
            "bags_by_occupied_seats": deepcopy(pv.get("bags_by_occupied_seats", {})),
            "annual_review_until": until("inspection_until"), "holds": [], "reports": [], "reminders": [], "paused_for": [],
            "pending": None, "review": {"by": "FIXTURE", "at": now.isoformat(), "note": "Test car from the approved fixture"},
            "created_at": now.isoformat()}

    # ---------- driver ----------
    def vehicle_list(self, driver):
        return [self._car_view(v) for v in self._cars_of(driver)]

    def vehicle_vin(self, vin):
        """What the VIN says: the details the driver doesn't have to type, and the ones left to choose."""
        vin = vin.strip().upper()
        if not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", vin):
            raise Problem(400, "VIN must be 17 letters and digits, without I, O or Q")
        today = self.clock().date()
        out = vin_decode.decode(vin, today)
        year = out["model_year"]
        problem = valid_vin(vin, year) if year else "VIN year code doesn't match the model year"
        if problem:
            raise Problem(400, problem)
        return out

    def vehicle_preview(self, body):
        today = self.clock().date()
        car = parse_car(body, today)
        return {"car": car, **classify(car, today)}

    def vehicle_add(self, driver, body):
        if not isinstance(body, dict) or "request_id" not in body:
            raise Problem(400, "request_id required")
        def operation():
            self._seed_profile_car(driver)   # the car they drive today stays active until they switch
            today, now = self.clock().date(), self.clock()
            car = parse_car(body, today)
            docs = parse_documents(body, car, today)
            if any(v["car"]["vin"] == car["vin"] and v["status"] != "RETIRED" for v in self._vehicles.values()):
                raise Problem(409, "This VIN is already registered in RideGuru")
            if len([v for v in self._vehicles.values() if v["driver"] == driver and v["status"] != "RETIRED"]) >= 5:
                raise Problem(409, "At most 5 cars per driver")
            proposed = classify(car, today)
            vid = f"car-{len(self._vehicles) + 1:06d}"
            row = {"id": vid, "driver": driver, "status": "SUBMITTED" if proposed["classes"] else "NOT_ELIGIBLE",
                   "active": False, "version": 1, "synthetic": True, "car": car, "proposed": proposed, "documents": docs,
                   "approved_classes": [], "bags_by_occupied_seats": {}, "annual_review_until": None, "holds": [],
                   "reports": [], "reminders": [], "paused_for": [], "pending": None, "review": None, "created_at": now.isoformat()}
            self._vehicles[vid] = row
            self._event("VEHICLE_SUBMITTED" if proposed["classes"] else "VEHICLE_NOT_ELIGIBLE", driver, driver)
            return 201, self._car_view(row)
        return self._once(driver, driver, "vehicle-add", body, operation)

    def _own_car(self, driver, vid, body):
        v = self._vehicles.get(vid)
        if not v or v["driver"] != driver or v["status"] == "RETIRED":
            raise Problem(404, "Car not found")
        if integer(body.get("expected_version"), 1, 10**6, "expected_version") != v["version"]:
            raise Problem(409, "Car changed; refresh")
        return v

    def vehicle_activate(self, driver, vid, body):
        def operation():
            v = self._own_car(driver, vid, body)
            if v["status"] != "APPROVED":
                raise Problem(409, "Only an approved car can be driven")
            if any(r.get("driver") == driver and r["status"] in ("ASSIGNED", "IN_PROGRESS") for r in self._requests.values()):
                raise Problem(409, "Switch cars after your booked rides: riders were told this car and plate")
            for other in self._vehicles.values():
                if other["driver"] == driver and other["active"]:
                    other.update(active=False, version=other["version"] + 1)
            v.update(active=True, version=v["version"] + 1)
            self._project(v)
            self._event("VEHICLE_ACTIVATED", driver, driver)
            return 200, self._car_view(v)
        return self._once(driver, vid, "vehicle-activate", body, operation)

    def vehicle_update(self, driver, vid, body):
        """New registration, insurance or emissions dates, the annual review or a fix for a hold: a reviewer checks it."""
        def operation():
            v = self._own_car(driver, vid, body)
            if v["status"] not in ("APPROVED", "PAUSED", "NEEDS_CHANGES"):
                raise Problem(409, "Nothing to update on this car")
            if v["pending"]:
                raise Problem(409, "An update is already waiting for review")
            kind = body.get("kind")
            if kind not in ("DOCUMENTS", "ANNUAL_REVIEW", "HOLD_FIX", "RESUBMIT"):
                raise Problem(400, "Choose an update: DOCUMENTS, ANNUAL_REVIEW, HOLD_FIX or RESUBMIT")
            today = self.clock().date()
            car = parse_car(body["car"], today) if kind == "RESUBMIT" else v["car"]
            if kind == "RESUBMIT" and car["vin"] != v["car"]["vin"]:
                raise Problem(400, "A different VIN is a different car: add it as a new car")
            docs = parse_documents(body, car, today)
            v["pending"] = {"kind": kind, "car": car, "documents": docs, "submitted_at": self.clock().isoformat()}
            if kind == "RESUBMIT":
                v.update(status="SUBMITTED", proposed=classify(car, today))
            v["version"] += 1
            self._event("VEHICLE_UPDATE_SUBMITTED", driver, driver)
            return 200, self._car_view(v)
        return self._once(driver, vid, "vehicle-update", body, operation)

    def vehicle_retire(self, driver, vid, body):
        def operation():
            v = self._own_car(driver, vid, body)
            if v["active"] and any(r.get("driver") == driver and r["status"] in ("ASSIGNED", "IN_PROGRESS") for r in self._requests.values()):
                raise Problem(409, "Finish or release your booked rides before removing the car you drive")
            v.update(status="RETIRED", active=False, version=v["version"] + 1)
            if driver in self._profiles and self._profiles[driver]["vehicle"].get("vehicle_id") == vid:
                self._profiles[driver]["vehicle"]["approved_classes"] = []   # no car, no class: fails closed
            self._event("VEHICLE_RETIRED", driver, driver)
            return 200, self._car_view(v)
        return self._once(driver, vid, "vehicle-retire", body, operation)

    # ---------- riders ----------
    def car_report(self, rider, rid, body):
        """A rider reports the car: dirty, smells, smoke, damage, or not the car the app showed."""
        def operation():
            r = self._requests.get(rid)
            if not r or r.get("passenger") != rider or not r.get("driver"):
                raise Problem(404, "Ride not found")
            if r["status"] not in ("ASSIGNED", "IN_PROGRESS", "COMPLETED"):
                raise Problem(409, "Report the car during or after a ride you took")
            if r["status"] == "COMPLETED" and self.clock() - dt(r.get("completed_at") or r["pickup_at"]) > timedelta(hours=48):
                raise Problem(409, "Car reports close 48 hours after the ride")
            issue = body.get("issue")
            if issue not in CAR_ISSUES:
                raise Problem(400, "Choose: " + ", ".join(CAR_ISSUES))
            v = next((x for x in self._vehicles.values() if x["driver"] == r["driver"] and x["active"]), None)
            if v is None:
                return 201, {"recorded": True, "hold": None}
            if any(x["ride_id"] == rid for x in v["reports"]):
                raise Problem(409, "This ride's car was already reported")
            now = self.clock()
            v["reports"].append({"ride_id": rid, "issue": issue, "at": now.isoformat()})
            recent = [x for x in v["reports"] if x["issue"] in CLEAN_ISSUES and now - dt(x["at"]) <= timedelta(days=30)]
            hold = None
            if issue in ("DAMAGE", "DIFFERENT_CAR"):
                hold = issue
            elif len(recent) >= 2:
                hold = "CLEANLINESS"
            if hold and not any(h["reason"] == hold and h["status"] == "ACTIVE" for h in v["holds"]):
                self._hold(v, hold, "Rider reports", "AUTOMATIC")
            v["version"] += 1
            self._event("VEHICLE_REPORTED", r["driver"], rider)
            return 201, {"recorded": True, "hold": hold}
        return self._once(rider, rid, "car-report", body, operation)

    # ---------- reviewers ----------
    def vehicle_queue(self):
        rows = [v for v in self._vehicles.values() if v["status"] == "SUBMITTED" or v["pending"]
                or any(h["status"] == "ACTIVE" for h in v["holds"])]
        return [self._car_view(v) for v in sorted(rows, key=lambda v: v["created_at"])]

    def vehicle_decide(self, reviewer, vid, body):
        def operation():
            v = self._vehicles.get(vid)
            if not v or v["status"] == "RETIRED":
                raise Problem(404, "Car not found")
            if integer(body.get("expected_version"), 1, 10**6, "expected_version") != v["version"]:
                raise Problem(409, "Car changed; refresh")
            decision = body.get("decision")
            if decision not in ("APPROVE", "NEEDS_CHANGES", "NOT_ELIGIBLE"):
                raise Problem(400, "Decision is APPROVE, NEEDS_CHANGES or NOT_ELIGIBLE")
            note = body.get("note")
            if not isinstance(note, str) or not 3 <= len(note.strip()) <= 300:
                raise Problem(400, "Say what you checked (3 to 300 characters)")
            pending, now = v["pending"], self.clock()
            docs = (pending or {}).get("documents") or v["documents"]
            if decision == "APPROVE":
                if docs["photos"] != "VALID_TEST_PHOTOS":
                    raise Problem(409, "Photos are blurry or missing: ask for new ones")
                if pending and pending["kind"] in ("DOCUMENTS", "ANNUAL_REVIEW", "HOLD_FIX") and v["status"] != "SUBMITTED":
                    v["documents"] = docs
                    if pending["kind"] == "ANNUAL_REVIEW":
                        v["annual_review_until"] = (now.date() + ANNUAL).isoformat()
                    if pending["kind"] == "HOLD_FIX":
                        for h in v["holds"]:
                            if h["status"] == "ACTIVE":
                                h.update(status="CLEARED", cleared_at=now.isoformat(), cleared_by=reviewer)
                        p = self._profiles.get(v["driver"])
                        if p is not None and v["active"]:   # the clean-car photos count as today's check
                            p["cleanliness"] = {"checked_at": now.isoformat(), **{k: True for k in CLEAN_FLAGS}}
                else:
                    car = (pending or {}).get("car") or v["car"]
                    cargo = body.get("bags_by_occupied_seats")
                    seats = car["passenger_seats"]
                    if (not isinstance(cargo, dict) or set(cargo) != {str(i) for i in range(1, seats + 1)}
                            or any(type(cargo[k]) is not int or not 0 <= cargo[k] <= 10 for k in cargo)
                            or any(cargo[str(i)] < cargo[str(i + 1)] for i in range(1, seats))):
                        raise Problem(400, "Measure the bags that fit with 1 to all passenger seats taken (never more as seats fill)")
                    # The measured trunk replaces the guess: a roomy sedan can earn Comfort, a small one can lose it.
                    proposed = classify(car, now.date(), max(cargo.values()))
                    chosen = body.get("classes")
                    if not isinstance(chosen, list) or not chosen or any(c not in proposed["classes"] for c in chosen) or len(set(chosen)) != len(chosen):
                        raise Problem(400, "Approve one or more of the classes this car fits: " + (", ".join(proposed["classes"]) or "none"))
                    v.update(car=car, documents=docs, proposed=proposed, approved_classes=chosen,
                             bags_by_occupied_seats=cargo, annual_review_until=(now.date() + ANNUAL).isoformat())
                v["status"] = "APPROVED"
            elif decision == "NEEDS_CHANGES":
                v["status"] = "NEEDS_CHANGES" if v["status"] == "SUBMITTED" else v["status"]
            else:
                v.update(status="NOT_ELIGIBLE", active=False)
            v.update(pending=None, review={"by": reviewer, "at": now.isoformat(), "decision": decision, "note": note.strip()},
                     version=v["version"] + 1)
            self._vehicle_upkeep_one(v)
            if v["active"] or (decision == "NOT_ELIGIBLE" and self._profiles.get(v["driver"], {}).get("vehicle", {}).get("vehicle_id") == vid):
                self._project(v)
            if decision == "APPROVE" and not any(x["driver"] == v["driver"] and x["active"] for x in self._vehicles.values()):
                v["active"] = True   # a driver's first approved car is the one they drive
                self._project(v)
            self._event("VEHICLE_" + decision, v["driver"], reviewer)
            return 200, self._car_view(v)
        return self._once(reviewer, vid, "vehicle-decision", body, operation)

    def vehicle_hold(self, reviewer, vid, body):
        def operation():
            v = self._vehicles.get(vid)
            if not v or v["status"] != "APPROVED" and v["status"] != "PAUSED":
                raise Problem(404, "Approved car not found")
            reason = body.get("reason")
            if reason not in HOLD_REASONS:
                raise Problem(400, "Choose: " + ", ".join(HOLD_REASONS))
            note = body.get("note")
            if not isinstance(note, str) or not 3 <= len(note.strip()) <= 300:
                raise Problem(400, "Say why (3 to 300 characters)")
            self._hold(v, reason, note.strip(), reviewer)
            v["version"] += 1
            return 200, self._car_view(v)
        return self._once(reviewer, vid, "vehicle-hold", body, operation)

    def _hold(self, v, reason, note, by):
        v["holds"].append({"reason": reason, "note": note, "by": by, "at": self.clock().isoformat(), "status": "ACTIVE"})
        self._vehicle_upkeep_one(v)
        if v["active"]:
            self._project(v)
        self._event("VEHICLE_HOLD_" + reason, v["driver"], by)

    # ---------- upkeep ----------
    def _vehicle_upkeep_one(self, v):
        """Pause a car whose documents or annual review lapsed, or that has a hold; note reminders before dates."""
        if v["status"] not in ("APPROVED", "PAUSED"):
            return
        today = self.clock().date()
        lapsed = [d["what"] for d in self._car_due(v) if date.fromisoformat(d["until"]) <= today]
        held = [h["reason"] for h in v["holds"] if h["status"] == "ACTIVE"]
        v["paused_for"] = lapsed + ["HOLD_" + h for h in held]
        v["status"] = "PAUSED" if v["paused_for"] else "APPROVED"
        for d in self._car_due(v):
            left = (date.fromisoformat(d["until"]) - today).days
            for days in REMIND_DAYS:
                key = f"{d['what']}:{d['until']}:{days}"
                if 0 < left <= days and key not in v["reminders"]:
                    v["reminders"].append(key)
                    self._event("VEHICLE_REMINDER_" + d["what"], v["driver"], "SYSTEM")
                    break

    def vehicle_upkeep(self):
        for v in self._vehicles.values():
            before = (v["status"], tuple(v.get("paused_for", ())))
            self._vehicle_upkeep_one(v)
            if v["active"] and before != (v["status"], tuple(v.get("paused_for", ()))):
                self._project(v)

    def _project(self, v):
        """Copy the active car into the driver's eligibility profile. Anything not approved fails closed."""
        p = self._profiles.get(v["driver"])
        if p is None:
            return
        old = p.get("vehicle") or {}
        held = {h["reason"] for h in v["holds"] if h["status"] == "ACTIVE"}
        ok = v["status"] in ("APPROVED", "PAUSED") and v["active"]
        docs, car = v["documents"], v["car"]
        # Texas: the emissions test must pass before registration renews, so the earlier date governs.
        registration = min(d for d in (docs["registration_until"], docs.get("emissions_until")) if d)
        p["vehicle"] = {
            **{k: ok for k in VEHICLE_FLAGS},
            "roadworthy": ok and not held & {"DAMAGE", "DIFFERENT_CAR", "OTHER", "DOCUMENTS"},
            "registration_until": registration + "T23:59:00-06:00", "insurance_until": docs["insurance_until"] + "T23:59:00-06:00",
            # Texas ended yearly safety inspections for private cars in 2025: RideGuru's own annual review takes their place.
            "inspection_until": (v["annual_review_until"] or "1970-01-01") + "T23:59:00-06:00",
            "doors": car["doors"], "passenger_seats": car["passenger_seats"],
            "bag_capacity": max(v["bags_by_occupied_seats"].values(), default=0),
            "bags_by_occupied_seats": deepcopy(v["bags_by_occupied_seats"]), "model_year": car["model_year"],
            "approved_classes": list(v["approved_classes"]) if ok else [],
            # Airport permits and test equipment are reviewed per driver for now (see docs/VEHICLES.md).
            "airport_authorized_until": deepcopy(old.get("airport_authorized_until", {})),
            "test_child_seats": old.get("test_child_seats", 0),
            "test_wheelchair_accessible": bool(old.get("test_wheelchair_accessible")) and car["wheelchair_ramp"],
            "vehicle_id": v["id"],
        }
        if "CLEANLINESS" in held:
            p["cleanliness"] = {**p.get("cleanliness", {}), **{k: False for k in CLEAN_FLAGS}}

    @staticmethod
    def vehicle_rules(today):
        """The public requirements, as the app shows them before a driver adds a car."""
        return {"max_age_years": MAX_AGE, "oldest_model_year": today.year - MAX_AGE, "min_passenger_seats": MIN_SEATS,
                "max_passenger_seats": MAX_SEATS, "doors": 4, "titles": ["CLEAN"], "plate_state": "TX",
                "emissions_counties": list(EMISSIONS_COUNTIES),
                "classes": [{"class": c, "name": CLASS_NAMES[c], "oldest_model_year": today.year - r[0], "min_passenger_seats": r[1],
                             "min_bags": r[2]} for c, r in CLASS_RULES.items()],
                "tiers": [{"tier": t, "classes": list(p.vehicles)} for t, p in PACKAGES.items()],
                "premium": {"makes": list(LUXURY_MAKES), "exterior": "BLACK", "interior": "Black leather or vegan leather"},
                "upkeep": ["Registration renewed every year (Texas)", "Annual emissions test in Harris, Fort Bend, Montgomery, Brazoria and Galveston counties",
                           "Insurance kept current", "RideGuru car review every 12 months, with photos",
                           "Cleanliness self-check each day you drive", "Two rider reports of a dirty car in 30 days pause the car until a clean check"],
                "synthetic": True}
