# SPDX-License-Identifier: AGPL-3.0-only
"""Internal command boundary for the protected, synthetic PostgreSQL core preview.

Not an HTTP server, public login, or payment adapter. The isolated startup
factory has no listener, Railway ingress, or production mode.
The transport must independently enforce protected-mode, Host/Origin, CSRF,
request size and session transport before invoking this module. No SQLite path.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from hashlib import sha256
from hmac import compare_digest
import ipaddress
from pathlib import Path
import json
import os
from types import MappingProxyType
from uuid import NAMESPACE_URL, uuid5
import re
import socket
import threading
import time
from urllib.parse import parse_qs

from .h3_candidates import Observation
from .local_routing import POINTS
from .postgres_dispatch_presence import MAX_INVITATIONS, PostgresDispatchPresence
from .postgres_console_reads import DASHBOARD_MAX, LIST_MAX, PostgresConsoleReads, _cursor
from .postgres_driver_business import (CODE_HOURS, NOTE_MAX, PAGE_MAX, POLICIES, REASONS,
                                       PostgresDriverBusiness, settings as business_settings)
from . import pilot_accounts, staging_gate
from .app import Problem
from .postgres_pilot_accounts import _digest, _principal
from .postgres_finance_reconcile import EXCEPTIONS, PAYMENT_STATES, PostgresFinanceReconcile
from .postgres_reservations import PostgresReservations, ReservationError, bounded, identifier, instant
from .postgres_staff_access import PostgresStaffAccess, capabilities
from .postgres_support_compliance import CATEGORIES, PRIORITY_DUE, STATES, PostgresSupportCompliance
from .postgres_return_advisory import PostgresReturnAdvisory
from .postgres_passenger_map import PostgresPassengerMap, load_places, point as _map_point
from .postgres_trip_tracking import PostgresTripTracking
from .postgres_ratings_tips import OFFER_MIN_RATINGS, TAGS as _RATING_TAGS, TIP_CHOICES, PostgresRatingsTips, averages
from .postgres_vehicle_garage import DECISIONS as GARAGE_DECISIONS, KINDS as GARAGE_KINDS, PostgresVehicleGarage
from .postgres_trip_completion import PostgresTripCompletion, TestCaptureEvidence, TestCaptureEvidenceStore
from .postgres_trip_start import TestAuthorizationEvidence, TestPaymentEvidenceStore
from .redis_geo_presence import MAX_VERSION, RedisGeoPresence


def _id(value):
    if type(value) is not str or len(value) != 36:
        raise ReservationError("INVALID_ID")
    return identifier(value)


def _when(value):
    if type(value) is not str or not 1 <= len(value) <= 48:
        raise ReservationError("INVALID_TIME")
    try:
        return instant(datetime.fromisoformat(value))
    except (ValueError, OverflowError):
        raise ReservationError("INVALID_TIME") from None


def _text(value, low, high):
    if type(value) is not str or not low <= len(value) <= high:
        raise ReservationError("INVALID_FIELDS")
    return value


def _number(low, high):
    return lambda value: bounded(value, low, high)


def _choice(choices):
    def validate(value):
        if type(value) is not str or value not in choices:
            raise ReservationError("INVALID_FIELDS")
        return value
    return validate


def _dashboard_cursor(value):
    if value is None:
        return None
    parsed = _cursor(value)
    if parsed is None or len(parsed) != 2:
        raise ReservationError("INVALID_CURSOR")
    return value


def _pin(value):
    if type(value) is not str or not re.fullmatch(r"[0-9]{6}", value):
        raise ReservationError("INVALID_PIN")
    return value


_version = _number(1, 2**63 - 1)
_ride = (("ride_id", _id), ("version", _version))
_mutate = (("key", _id),) + _ride
_catalog = _choice(POINTS)


def _statement_day(value):
    # An inclusive Houston calendar day, YYYY-MM-DD, or omitted (the finance default period).
    if value is None:
        return None
    if type(value) is not str or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ReservationError("INVALID_PERIOD")
    return value


def _optional_id(value):
    return None if value is None else _id(value)


def _labelled_point(value):
    return _map_point(value, label=True)


def _optional_point(value):
    return None if value is None else _map_point(value)


def _rating_tags(value):
    if type(value) is not list or len(value) > 3 or any(type(t) is not str or t not in _RATING_TAGS for t in value):
        raise ReservationError("INVALID_TAGS")
    return value


def _accuracy(value):
    # A browser reports accuracy in metres as a float; keep whole metres, rounded up.
    if type(value) not in (int, float) or value != value or not 0 < value <= 10_000:
        raise ReservationError("INVALID_NUMBER")
    return -int(-value // 1)


def _strict_bool(value):
    if type(value) is not bool:
        raise ReservationError("INVALID_CHOICE")
    return value


def _settings(value):
    # Reject non-scalar/unhashable workdays and overlarge nested structures
    # before canonical settings() checks exact fields, limits, hours and days.
    if (type(value) is not dict or type(value.get("workdays")) is not list
            or len(value["workdays"]) > 7 or any(type(d) is not int for d in value["workdays"])):
        raise ReservationError("INVALID_SETTINGS")
    return business_settings(value)


def _note(value):
    if type(value) is not str or len(value) > NOTE_MAX:
        raise ReservationError("INVALID_NOTE")
    return value


def _policy(value):
    if type(value) is not str or value not in POLICIES:
        raise ReservationError("INVALID_POLICY")
    return value


_business_version = _number(1, 2**62)
_business_key = (("key", _id),)
_BUSINESS_FIELDS = MappingProxyType({
    "business": (),
    "configure": _business_key + (("expected_version", _number(0, 2**62)), ("body", _settings)),
    "issue_code": _business_key + (("hours", _number(*CODE_HOURS)),),
    "customers": (("limit", _number(1, PAGE_MAX)), ("after", _optional_id)),
    "remove_customer": _business_key + (("rider", _id), ("expected_version", _business_version)),
    "set_note": _business_key + (("rider", _id), ("expected_version", _business_version), ("note", _note)),
    "propose": _business_key + (("rider", _id), ("start", _when), ("end", _when),
                                ("seats", _number(1, 6)), ("fare_cents", _number(1, 1000000))),
    "withdraw": _business_key + (("proposal", _id), ("version", _business_version)),
    "upcoming": (("limit", _number(1, PAGE_MAX)),),
    "proposals": (),
    "join": _business_key + (("code", lambda v: _text(v, 3, 20)), ("consent", _strict_bool)),
    "leave": _business_key + (("driver", _id),),
    "prefer": _business_key + (("ride", _id), ("version", _business_version), ("driver", _id), ("policy", _policy)),
    "answer": _business_key + (("proposal", _id), ("version", _business_version), ("accept", _strict_bool)),
    "my_drivers": (),
    "passenger_proposals": (),
})

# Business SQL diagnostics are not a public message channel. Only the known
# domain errors and strict boundary/session errors can be returned by these
# actions; the existing HTTP response never includes exception details.
_BUSINESS_ERRORS = frozenset({
    "UNAUTHENTICATED", "FORBIDDEN", "NOT_FOUND", "INVALID_FIELDS", "INVALID_ID",
    "INVALID_NUMBER", "INVALID_TIME", "INVALID_CHOICE", "INVALID_SETTINGS",
    "INVALID_NOTE", "INVALID_POLICY", "INVALID_WINDOW", "STALE_VERSION",
    "STALE_RIDE", "BUSINESS_REQUIRED", "CONSENT_REQUIRED", "CUSTOMER_LIMIT",
    "NOT_YOUR_CUSTOMER", "NOT_YOUR_DRIVER", "NOT_OPEN", "NO_SUCH_CODE",
    "CODE_EXPIRED", "CODE_USED", "TOO_MANY_TRIES", "NOTICE_REQUIRED",
    "TOO_FAR_AHEAD", "ALREADY_OFFERED", "IDEMPOTENCY_MISMATCH", "CONFLICT",
    "RETRY_SAME_KEY", "DRIVER_INELIGIBLE", "COMPLIANCE_HOLD",
    "PREFERRED_DRIVER", "OWN_CUSTOMERS_ONLY", "UNAVAILABLE", *REASONS,
})


def _nested(validators):
    def validate(value):
        if value is None:
            return None
        if type(value) is not dict or value.keys() - validators.keys():
            raise ReservationError("INVALID_FILTER")
        return {key: validators[key](item) for key, item in value.items()}
    return validate


def _calendar_date(value):
    if type(value) is not str or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ReservationError("INVALID_PERIOD")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise ReservationError("INVALID_PERIOD") from None
    return value


def _case_owner(value):
    return "me" if value == "me" else _id(value)


_staff_limit = ("limit", _number(1, LIST_MAX))
_staff_offset = ("offset", _number(0, 5000))
_staff_ids = (("after", _optional_id),)
_period_fields = {"from": _calendar_date, "to": _calendar_date}
_page_fields = dict((_staff_limit, _staff_offset))
_STAFF_FIELDS = MappingProxyType({
    "staff_session": (), "ops_overview": (), "ops_attention": (_staff_limit,),
    "ops_rides": (("filters", _nested({"status": lambda v: _text(v, 1, 32), "driver": _id, "rider": _id,
                                      "window_from": _when, "window_to": _when})),
                  _staff_limit, ("before", _dashboard_cursor)),
    "ops_ride": (("ride_id", _id),),
    "ops_drivers": (("filters", _nested({"eligible": _strict_bool})), _staff_limit) + _staff_ids,
    "ops_riders": (("filters", _nested({})), _staff_limit) + _staff_ids,
    "staff_roster": (_staff_limit,) + _staff_ids,
    "staff_audit": (_staff_limit, ("before", _optional_id), ("target", _optional_id)),
    "support_queue": (("filters", _nested({"state": _choice(STATES), "category": _choice(CATEGORIES),
                                           "priority": _choice(PRIORITY_DUE), "owner": _case_owner,
                                           "overdue": _strict_bool})), _staff_limit, _staff_offset),
    "support_detail": (("case_id", _id),),
    "compliance_holds": (("driver", _optional_id), ("active_only", _strict_bool), _staff_limit),
    "finance_summary": (("query", _nested(_period_fields)),),
    "finance_rides": (("query", _nested({**_period_fields, **_page_fields,
                                        "payment_state": _choice(PAYMENT_STATES), "driver": _id})),),
    "finance_drivers": (("query", _nested(_period_fields)),),
    "finance_exceptions": (("query", _nested({**_period_fields, **_page_fields, "code": _choice(EXCEPTIONS),
                                             "status": _choice(("OPEN", "ACKNOWLEDGED", "EXPLAINED"))})),),
})
# #234 garage. Driver actions use the driver session; the review actions need a staff session with
# drivers.verify and staff mode, like every other staff action.
_GARAGE_FIELDS = MappingProxyType({
    "garage": (),
    "add_vehicle": (("key", _id), ("make", lambda v: _text(v, 1, 30)), ("model", lambda v: _text(v, 1, 40)),
                    ("plate", lambda v: _text(v, 5, 8)), ("seats", _number(1, 6))),
    "renew_vehicle": (("key", _id), ("vehicle_id", _id)),
})
_GARAGE_STAFF_FIELDS = MappingProxyType({
    "vehicle_reviews": (("limit", _number(1, 32)),),
    "review_vehicle": (("key", _id), ("kind", _choice(GARAGE_KINDS)), ("subject_id", _id),
                       ("evidence_version", _number(1, 100000)), ("decision", _choice(GARAGE_DECISIONS)),
                       ("reason", lambda v: _text(v, 3, 280))),
})
_STAFF_ERRORS = frozenset({"UNAUTHENTICATED", "FORBIDDEN", "NOT_FOUND", "UNKNOWN_ACTION", "UNAVAILABLE",
                           "INVALID_FIELDS", "INVALID_FILTER", "INVALID_NUMBER", "INVALID_ID", "INVALID_TIME",
                           "INVALID_PERIOD", "INVALID_CHOICE", "INVALID_CURSOR", "INVALID_PAGE", "UNKNOWN_FILTER",
                           "FINANCE_SOURCE_MISSING"})
_GARAGE_STAFF_ERRORS = _STAFF_ERRORS | {"ALREADY_DECIDED", "STALE_EVIDENCE", "FIXTURE_PLATE_IN_USE", "INVALID_REVIEW",
                                         "INVALID_REASON", "IDEMPOTENCY_MISMATCH", "CONFLICT", "RETRY_SAME_KEY"}


# All public fields are explicitly enumerated. Neither a caller-supplied actor
# nor a provider/payment evidence flag nor arbitrary coordinates can enter.
_FIELDS = MappingProxyType({
    "login": (("username", lambda v: _text(v, 3, 32)),
              ("password", lambda v: _text(v, 12, 128))),
    "logout": (),
    "request": (("key", _id), ("start", _when), ("end", _when), ("seats", _number(1, 6))),
    "set_pickup": _ride + (("pickup", _catalog), ("mode", _choice(("NEARBY", "SCHEDULED")))),
    "set_dropoff": _mutate + (("dropoff", _catalog),),
    "set_readiness": _mutate + (("state", _choice(("COMING_OUT", "AT_CAR"))),),
    "enable": (("consent_seconds", _number(1, 300)), ("online_seconds", _number(1, 60))),
    "publish_catalog": (("location", _catalog), ("epoch", _number(1, MAX_VERSION))),
    "revoke": (),
    "discover": _ride + (("limit", _number(1, MAX_INVITATIONS)),),
    "offer": _mutate + (("fare_cents", _number(1, 1000000)),),
    "decline_invitation": _mutate,
    "driver_online_status": (),
    "reserve": _mutate + (("offer_id", _id),),
    "cancel": _mutate,
    "release": _mutate,
    "assign": _mutate + (("vehicle_id", _id),),
    "arrive": _mutate,
    "release_assignment": _mutate,
    "cancel_assignment": _mutate,
    "assignment": (("ride_id", _id),),
    "issue_pickup_pin": _mutate,
    "start_ride": _mutate + (("pin", _pin),),
    "complete_ride": _mutate,
    "completion_status": (("ride_id", _id),),
    "history": (("limit", _number(1, 100)),),
    "passenger_ride": (("ride_id", _id),),
    "driver_invitations": (),
    "driver_ride": (("ride_id", _id),),
    "driver_current_rides": (("limit", _number(1, 32)),),
    "driver_vehicles": (),
    # #235 earnings statement: the driver's own completed rides and test capture evidence.
    "driver_statement": (("from", _statement_day), ("to", _statement_day),
                         ("limit", _number(1, DASHBOARD_MAX)), ("before", _dashboard_cursor)),
    # #236 return advisory: read-only advice over the driver's own itinerary and live invitations.
    "return_advisory": (("anchor_ride_id", _id), ("destination", _catalog), ("deadline_minutes", _number(30, 720)),
                        ("max_wait_minutes", _number(0, 180)), ("cost_cents_per_mile", _number(0, 300)),
                        ("time_cents_per_hour", _number(0, 30000)), ("min_value_cents", _number(0, 100000)),
                        ("hypothetical_fare_cents", _number(0, 100000)), ("at_airport", _strict_bool)),
    # #243 map-first passenger journey: local OSM search, road route, anonymous nearby cars, exact places.
    # #246 post-trip rating and one synthetic tip, by the passenger who owns the completed ride.
    "rate_ride": (("key", _id), ("ride_id", _id), ("stars", _number(1, 5)), ("tags", _rating_tags)),
    "tip_ride": (("key", _id), ("ride_id", _id), ("choice", _choice(TIP_CHOICES)), ("amount_cents", _number(0, 5000))),
    "driver_rating": (),
    "map_status": (),
    "place_search": (("q", lambda v: _text(v, 1, 80)), ("near", _optional_point)),
    "place_reverse": (("point", _map_point),),
    "nearby_cars": (("point", _map_point), ("seats", _number(1, 6))),
    "trip_quote": (("pickup", _map_point), ("dropoff", _map_point), ("seats", _number(1, 6))),
    "set_places": _ride + (("pickup", _labelled_point), ("dropoff", _labelled_point)),
    "ride_route": (("ride_id", _id),),
    # #249 assigned-driver live location, bound to one trip.
    "share_location": (("ride_id", _id), ("share", _strict_bool)),
    "post_location": (("ride_id", _id), ("point", _map_point), ("accuracy_m", _accuracy),
                      ("observed_at", _when)),
    "driver_location": (("ride_id", _id),),
    "driver_dashboard": (("closed_limit", _number(1, DASHBOARD_MAX)),
                         ("closed_before", _dashboard_cursor)),
    **_BUSINESS_FIELDS,
    **_STAFF_FIELDS,
    **_GARAGE_FIELDS,
    **_GARAGE_STAFF_FIELDS,
})


# Commands after which a ride has no assigned, active trip: live location is deleted.
# ("cancel" and "release" act only before assignment, when no trip location can exist.)
_TRIP_ENDS = frozenset({"release_assignment", "cancel_assignment", "complete_ride"})


def parse_preview_command(action, body):
    """Return canonical positional values; reject unknown actions and keys."""
    if type(action) is not str or action not in _FIELDS:
        raise ReservationError("UNKNOWN_ACTION")
    fields = _FIELDS[action]
    if type(body) is not dict or set(body) != {name for name, _ in fields}:
        raise ReservationError("INVALID_FIELDS")
    return tuple(validator(body[name]) for name, validator in fields)


def _json_safe(value):
    if isinstance(value, datetime):
        return instant(value).isoformat()
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    return value


class PostgresProtectedPreview:
    """Internal composition; accepts only already-isolated trusted services.

    No migration, bootstrap, connection creation, network listener, or provider
    call is performed here. The existing command engines recheck session,
    ownership, versions, idempotency and durable eligibility.
    """
    def __init__(self, connect, schema, presence, *, pickup_key, staff_enabled=False):
        self._db = PostgresReservations(connect, schema)
        self._rides = PostgresTripCompletion(connect, schema, pickup_key=pickup_key)
        self._dispatch = PostgresDispatchPresence(connect, schema, presence)
        self._authorization = TestPaymentEvidenceStore(connect, schema)
        self._capture = TestCaptureEvidenceStore(connect, schema)
        self._console = PostgresConsoleReads(connect, schema)
        self._business = PostgresDriverBusiness(connect, schema)
        self.staff_enabled = staff_enabled is True
        self._staff = PostgresStaffAccess(connect, schema)
        self._support = PostgresSupportCompliance(connect, schema)
        self._finance = PostgresFinanceReconcile(connect, schema)
        self._garage = PostgresVehicleGarage(connect, schema)
        self._returns = PostgresReturnAdvisory(connect, schema)
        self._map = PostgresPassengerMap(connect, schema, presence)
        self._ratings = PostgresRatingsTips(connect, schema)
        self._tracking = PostgresTripTracking(connect, schema, presence)
        # Static bound method map, never dispatch by arbitrary caller attribute.
        self._commands = MappingProxyType({
            "request": self._rides.request, "offer": self._rides.offer,
            "decline_invitation": self._rides.decline_invitation,
            "driver_online_status": self._dispatch.online_status,
            "reserve": self._reserve, "cancel": self._rides.cancel,
            "release": self._rides.release, "assign": self._rides.assign,
            "arrive": self._rides.arrive, "release_assignment": self._rides.release_assignment,
            "cancel_assignment": self._rides.cancel_assignment, "assignment": self._assignment,
            "set_dropoff": self._rides.set_dropoff, "set_readiness": self._rides.set_readiness,
            "issue_pickup_pin": self._rides.issue_pickup_pin, "start_ride": self._rides.start_ride,
            "complete_ride": self._complete, "completion_status": self._completion_status,
            "history": self._rides.history, "set_pickup": self._dispatch.set_pickup,
            "revoke": self._dispatch.revoke, "passenger_ride": self._passenger_ride,
            "driver_invitations": self._driver_invitations, "driver_vehicles": self._driver_vehicles,
            "driver_statement": self._driver_statement, "return_advisory": self._returns.advise,
            "driver_ride": self._driver_ride,
            "rate_ride": self._ratings.rate, "tip_ride": self._ratings.tip, "driver_rating": self._ratings.driver_rating,
            "map_status": self._map.status, "place_search": self._map.search, "place_reverse": self._map.reverse,
            "nearby_cars": self._map.nearby, "trip_quote": self._map.quote, "set_places": self._map.set_places,
            "ride_route": self._map.ride_route,
            "share_location": self._tracking.share, "post_location": self._tracking.post,
            "driver_location": self._tracking.location,
            "driver_current_rides": self._driver_current_rides,
            "driver_dashboard": self._driver_dashboard,
            "business": self._business.business, "configure": self._business.configure,
            "issue_code": self._business.issue_code, "customers": self._business.customers,
            "remove_customer": self._business.remove_customer, "set_note": self._business.set_note,
            "propose": self._business_propose, "withdraw": self._business.withdraw,
            "upcoming": self._business.upcoming, "proposals": self._driver_proposals,
            "join": self._business.join, "leave": self._business.leave, "prefer": self._business.prefer,
            "answer": self._business.answer, "my_drivers": self._business.my_drivers,
            "passenger_proposals": self._passenger_proposals,
            "publish_catalog": self._publish_catalog,
            "garage": self._garage.garage, "add_vehicle": self._add_vehicle,
            "renew_vehicle": self._garage.request_renewal, "vehicle_reviews": self._garage.review_queue,
            "review_vehicle": self._garage.review,
            "staff_session": self._staff_session, "ops_overview": self._console.staff_ops_overview,
            "ops_attention": self._console.staff_ops_attention, "ops_rides": self._console.staff_ops_rides,
            "ops_ride": self._console.staff_ops_ride, "ops_drivers": self._console.staff_ops_drivers,
            "ops_riders": self._console.staff_ops_riders, "staff_roster": self._staff.roster,
            "staff_audit": self._staff.audit_page, "support_queue": self._support.queue,
            "support_detail": self._support_detail, "compliance_holds": self._support.holds,
            "finance_summary": self._finance.summary, "finance_rides": self._finance.rides,
            "finance_drivers": self._finance_drivers, "finance_exceptions": self._finance.exceptions,
        })

    def execute(self, action, body, *, token=None):
        args = parse_preview_command(action, body)
        if action == "login":
            if token is not None:
                raise ReservationError("INVALID_SESSION_CONTEXT")
            # Internal session token for the future protected transport only.
            result = self._rides.login(*args)
            if result["role"] == "staff":
                try:
                    if not self.staff_enabled:
                        raise ReservationError("FORBIDDEN")
                    self._staff_session(result["token"])
                except ReservationError:
                    self._rides.logout(result["token"])
                    raise ReservationError("UNAUTHENTICATED") from None
            return result
        _digest(token)
        if (action in _STAFF_FIELDS or action in _GARAGE_STAFF_FIELDS) and not self.staff_enabled:
            raise ReservationError("FORBIDDEN")
        if action == "logout":
            self._rides.logout(token)
            return {"logged_out": True, "synthetic": True}
        if action == "enable":
            result = self._dispatch.enable(token, consent_seconds=args[0], online_seconds=args[1])
        elif action == "discover":
            result = self._dispatch.discover(token, args[0], args[1], limit=args[2])
        else:
            result = self._commands[action](token, *args)
            if action in _TRIP_ENDS:
                self._tracking.end(args[1])        # #249: nothing of a trip's location outlives it
        return _json_safe(result)

    def _staff_session(self, token):
        session = self._staff.session(token)
        if not session["capabilities"]:
            raise ReservationError("FORBIDDEN")
        return {"role": session["role"], "role_label": session["role_label"], "status": session["status"],
                "capabilities": session["capabilities"],
                # Vehicle review (#234) is the one staff decision; everything else stays read-only.
                "read_only": "drivers.verify" not in session["capabilities"], "synthetic": True}

    def _add_vehicle(self, token, key, make, model, plate, seats):
        return self._garage.submit_registration(token, key, make=make, model=model, plate=plate, seats=seats)

    @staticmethod
    def _assigned_vehicle(cur, ride, driver=None):
        # The car actually booked: the immutable assignment snapshot, with the label captured at
        # assignment when the vehicle had approved garage details (older rows: unavailable).
        cur.execute("""SELECT a.vehicle_seats, l.make, l.model, l.plate FROM reservation h
                       JOIN synthetic_assignment_snapshot a ON a.reservation_id = h.id
                       LEFT JOIN fixture_assignment_vehicle_label l ON l.reservation_id = a.reservation_id
                       WHERE h.ride_id=%s AND h.status IN ('HELD_TEST','COMPLETED_TEST')
                         AND (%s::uuid IS NULL OR h.driver_id=%s::uuid)
                       ORDER BY h.status='HELD_TEST' DESC LIMIT 1""", (ride, driver, driver))
        row = cur.fetchone()
        if row is None:
            return None
        return {"seats": row[0], "details_available": row[1] is not None,
                "make": row[1], "model": row[2], "plate": row[3]}

    def _support_detail(self, token, case_id):
        result = self._support.detail(token, case_id)
        for field in ("events", "holds"):
            result[field + "_truncated"] = len(result[field]) > LIST_MAX
            result[field] = result[field][:LIST_MAX]
        for event in result["events"]:
            event.pop("data", None)
        return result

    def _finance_drivers(self, token, query):
        result = self._finance.drivers(token, query)
        result["items_truncated"] = len(result["items"]) > LIST_MAX
        result["items"] = result["items"][:LIST_MAX]
        return result

    def _business_propose(self, token, key, rider, start, end, seats, fare_cents):
        # The canonical command's internal receipt includes private helper
        # fields; expose only its public view, including on replay.
        result = self._business.propose(token, key, rider, start, end, seats, fare_cents)
        return self._business._public(result)

    def _driver_proposals(self, token):
        return self._business.proposals(token, "driver")

    def _passenger_proposals(self, token):
        return self._business.proposals(token, "passenger")

    def _driver_statement(self, token, date_from, date_to, limit, before):
        return self._console.driver_statement(token, date_from=date_from, date_to=date_to, limit=limit, before=before)

    def _driver_dashboard(self, token, closed_limit, closed_before):
        return self._console.driver_dashboard(token, closed_limit, closed_before, include_payments=True, include_declines=True)

    def _test_reference(self, kind, reservation):
        # Stable across process restarts and retries, separate from actual
        # provider references. Never accept these values from a browser.
        return str(uuid5(NAMESPACE_URL, f"rideguru:protected-preview:{self._db.schema}:{kind}:{reservation}"))

    def _reserve(self, token, key, ride, version, offer):
        result = self._rides.reserve(token, key, ride, version, offer)
        reservation = result["reservation_id"]
        reference = self._test_reference("authorization", reservation)
        # The canonical reservation command committed already. Read only its
        # immutable held terms, not client fields or a newer reservation.
        with self._db.transaction() as cur:
            cur.execute("""SELECT r.window_end, r.fare_cents, r.status,
                        a.provider_reference, a.fare_cents, a.currency, a.valid_until, a.status
                        FROM reservation r LEFT JOIN test_payment_authorization a
                        ON a.reservation_id=r.id WHERE r.id=%s AND r.ride_id=%s""",
                        (reservation, ride))
            row = cur.fetchone()
        if row is None or row[1] != result["fare_cents"]:
            return {**result, "payment_status": "UNCONFIRMED_TEST"}
        expiry = row[0] + timedelta(hours=1)
        if row[7] is not None:
            # Historical receipt: report the current evidence state instead
            # of reauthorizing an expired, voided or completed reservation.
            if (str(row[3]), row[4], row[5], row[6]) != (reference, row[1], "USD", expiry):
                return {**result, "payment_status": "UNCONFIRMED_TEST"}
            return {**result, "payment_status": row[7]}
        if row[2] != "HELD_TEST":
            return {**result, "payment_status": "UNCONFIRMED_TEST"}
        try:
            pay = self._authorization.record(ride, TestAuthorizationEvidence(
                reservation, reference, row[1], "USD", expiry))
        except ReservationError:
            # The ride remains reserved. No invented authorization; replay
            # the same reservation key to retry the isolated evidence step.
            return {**result, "payment_status": "UNCONFIRMED_TEST"}
        return {**result, "payment_status": pay["status"]}

    def _complete(self, token, key, ride, version):
        result = self._rides.complete_ride(token, key, ride, version)
        if result["payment_status"] != "CAPTURE_REQUIRED":
            return result  # Never turn an expired authorization into capture.
        reservation = result["reservation_id"]
        # The committed completion timestamp is a stable *simulated* capture
        # instant. The canonical store validates the authorization/amount,
        # completion time and exact replay, and writes the balanced journal.
        try:
            captured = self._capture.record(ride, TestCaptureEvidence(
                reservation, self._test_reference("authorization", reservation),
                self._test_reference("capture", reservation), result["fare_cents"],
                result["currency"], _when(result["completed_at"])))
        except ReservationError:
            # Completion is durable independently of payment. Retry the same
            # completion key; completion_status reads the actual SQL status.
            return {**result, "payment_status": "UNCONFIRMED_TEST"}
        return {**result, "payment_status": captured["payment_status"]}

    def _publish_catalog(self, token, location, epoch):
        # Only server catalog coordinates and a server-derived driver/lease.
        # Rechecked by publish() in a fresh transaction before touching Redis.
        with self._db.transaction() as cur:
            _, role, driver = _principal(cur, _digest(token))
            if role != "driver":
                raise ReservationError("FORBIDDEN")
            cur.execute("""SELECT clock_timestamp(), LEAST(consent_until, online_until)
                        FROM driver_discovery WHERE driver_id=%s AND epoch=%s
                        AND consent_until>clock_timestamp() AND online_until>clock_timestamp()""",
                        (driver, epoch))
            row = cur.fetchone()
        if row is None:
            return {"cache_status": "NOT_AUTHORIZED", "synthetic": True}
        now, until = row
        lat, lon = POINTS[location]
        observation = Observation(driver, self._db.schema, lat, lon,
                                  now - timedelta(milliseconds=250), until, True)
        return {"cache_status": self._dispatch.publish(token, observation, epoch=epoch),
                "synthetic": True}

    @staticmethod
    def _fixture_context(status, pickup, dropoff, assigned, state, updated, *, driver):
        # The server (not the page) gates navigation phase and assigned
        # passenger context. Neither a catalog label nor readiness is location,
        # pickup verification, or authorization to start.
        prestart = bool(assigned and status in ("ASSIGNED_TEST","ARRIVED_TEST"))
        nav = None
        if driver and assigned:
            if status=="ASSIGNED_TEST" and pickup:
                nav={"kind":"PICKUP","catalog":pickup}
            elif status=="IN_PROGRESS_TEST" and dropoff:
                nav={"kind":"DROPOFF","catalog":dropoff}
        result={"dropoff":dropoff,"readiness":(state or "UNKNOWN") if prestart else None,
                "readiness_updated_at":updated if prestart else None}
        if driver:
            result.update(navigation_target=nav,
                          contact_alias="Test passenger (no contact relay)" if prestart else None)
        return result

    def _assignment(self, token, ride):
        # Keep canonical assignment authorization and response. Recheck exact
        # version, current hold and caller before adding protected context; a
        # release/arrival/start between these transactions returns stale.
        result=self._rides.assignment(token,ride)
        with self._db.transaction() as cur:
            _,role,actor=_principal(cur,_digest(token))
            cur.execute("""SELECT r.status,r.version,c.pickup_catalog,t.dropoff_catalog,
                                  f.state,f.updated_at
                           FROM ride r JOIN reservation h ON h.ride_id=r.id
                           JOIN synthetic_assignment_snapshot a ON a.reservation_id=h.id
                           LEFT JOIN synthetic_dispatch_context c ON c.ride_id=r.id
                           LEFT JOIN fixture_ride_itinerary t ON t.ride_id=r.id
                           LEFT JOIN fixture_passenger_readiness f ON f.reservation_id=a.reservation_id
                              AND f.ride_version=r.version
                              AND r.status IN ('ASSIGNED_TEST','ARRIVED_TEST')
                           WHERE r.id=%s AND h.id=%s AND h.status='HELD_TEST'
                             AND ((%s='passenger' AND r.rider_id=%s) OR (%s='driver' AND h.driver_id=%s))
                           FOR SHARE OF r""",(ride,result["reservation_id"],role,actor,role,actor))
            row=cur.fetchone()
            if row is None or row[1]!=result["version"] or row[0]!=result["status"]:
                raise ReservationError("STALE_RIDE")
            vehicle = self._assigned_vehicle(cur, ride, actor if role == "driver" else None)
        result.update(self._fixture_context(row[0],row[2],row[3],True,row[4],row[5],driver=role=="driver"))
        result["assigned_vehicle"] = vehicle
        return result

    def _passenger_ride(self, token, ride):
        with self._db.transaction() as cur:
            _, role, actor = _principal(cur, _digest(token))
            if role != "passenger":
                raise ReservationError("FORBIDDEN")
            cur.execute("""SELECT r.status,r.version,r.window_start,r.window_end,r.seats,
                            c.pickup_catalog,c.mode,t.dropoff_catalog,
                            r.status='REQUESTED' AND t.ride_id IS NULL AND NOT EXISTS
                              (SELECT 1 FROM invitation i WHERE i.ride_id=r.id),
                            a.reservation_id IS NOT NULL,f.state,f.updated_at
                       FROM ride r
                       LEFT JOIN synthetic_dispatch_context c ON c.ride_id=r.id
                       LEFT JOIN fixture_ride_itinerary t ON t.ride_id=r.id
                       LEFT JOIN reservation h ON h.ride_id=r.id AND h.status='HELD_TEST'
                       LEFT JOIN synthetic_assignment_snapshot a ON a.reservation_id=h.id
                       LEFT JOIN fixture_passenger_readiness f ON f.reservation_id=a.reservation_id
                         AND f.ride_version=r.version AND r.status IN ('ASSIGNED_TEST','ARRIVED_TEST')
                       WHERE r.id=%s AND r.rider_id=%s FOR SHARE OF r""", (ride, actor))
            row = cur.fetchone()
            if row is None:
                raise ReservationError("NOT_FOUND")
            cur.execute("""SELECT id,fare_cents,currency,expires_at,driver_id FROM offer
                           WHERE ride_id=%s AND ride_version=%s AND expires_at>clock_timestamp()
                           ORDER BY fare_cents,id LIMIT 32""", (ride, row[1]))
            found = cur.fetchall() if row[0]=="REQUESTED" else []
            # #246: a driver's average only once they have OFFER_MIN_RATINGS ratings; never their id.
            rated = averages(cur, [o[4] for o in found], OFFER_MIN_RATINGS)
            offers = [{"offer_id": str(o), "fare_cents": fare, "currency": currency, "expires_at": exp,
                       "driver_rating": rated.get(str(d))} for o, fare, currency, exp, d in found]
            vehicle = self._assigned_vehicle(cur, ride)
        return {"ride_id": ride, "status": row[0], "version": row[1], "start": row[2], "assigned_vehicle": vehicle,
                "end": row[3], "seats": row[4], "pickup": row[5], "mode": row[6],
                "offers": offers, "synthetic": True,"dropoff_editable":row[8],
                **self._fixture_context(row[0],row[5],row[7],row[9],row[10],row[11],driver=False)}

    def _completion_status(self, token, ride):
        # The canonical receipt, plus the synthetic tip and the passenger's own rating (#246).
        result = self._rides.completion_status(token, ride)
        with self._db.transaction() as cur:
            _, role, actor = _principal(cur, _digest(token))
            extras = PostgresRatingsTips.receipt_extras(cur, result["ride_id"], role)
        tip = extras["tip"]["tip_cents"] if extras["tip"] else 0
        return {**result, **extras, "total_cents": result["fare_cents"] + tip}

    def _driver_invitations(self, token):
        with self._db.transaction() as cur:
            _, role, actor = _principal(cur, _digest(token))
            if role != "driver":
                raise ReservationError("FORBIDDEN")
            cur.execute("""SELECT r.id,r.version,r.window_start,r.window_end,r.seats,
                                  i.expires_at,c.pickup_catalog,t.dropoff_catalog
                           FROM invitation i JOIN ride r ON r.id=i.ride_id
                           JOIN synthetic_dispatch_context c ON c.ride_id=r.id
                           LEFT JOIN fixture_ride_itinerary t ON t.ride_id=r.id
                           WHERE i.driver_id=%s AND i.ride_version=r.version
                             AND r.status='REQUESTED' AND i.expires_at>clock_timestamp()
                             AND NOT EXISTS (SELECT 1 FROM invitation_decline x WHERE x.ride_id=i.ride_id
                               AND x.ride_version=i.ride_version AND x.driver_id=i.driver_id)
                           ORDER BY i.expires_at,r.id LIMIT 32""", (actor,))
            result = [{"ride_id": str(r), "version": v, "start": start, "end": end,
                       "seats": seats, "expires_at": exp, "pickup": pickup,"dropoff":dropoff}
                      for r,v,start,end,seats,exp,pickup,dropoff in cur.fetchall()]
        return {"invitations": result, "synthetic": True}

    @classmethod
    def _driver_ride_view(cls,row):
        rid,status,version,start,end,seats,pickup,fare,dropoff,assigned,readiness,updated=row
        return {"ride_id":str(rid),"status":status,"version":version,"start":start,
                "end":end,"seats":seats,"pickup":pickup,"fare_cents":fare,
                "currency":"USD" if fare is not None else None,"synthetic":True,
                **cls._fixture_context(status,pickup,dropoff,assigned,readiness,updated,driver=True)}

    def _driver_current_rides(self, token, limit):
        """Bounded current offers and held rides only; no Redis or route calls."""
        with self._db.transaction() as cur:
            _, role, actor = _principal(cur, _digest(token))
            if role != "driver":
                raise ReservationError("FORBIDDEN")
            cur.execute("""SELECT id,status,version,window_start,window_end,seats,pickup_catalog,fare_cents,
                                  dropoff_catalog,assigned,state,updated_at FROM (
                             SELECT r.id,r.status,r.version,r.window_start,r.window_end,r.seats,
                                    c.pickup_catalog,h.fare_cents,t.dropoff_catalog,
                                    a.reservation_id IS NOT NULL AS assigned,f.state,f.updated_at,0 AS priority
                             FROM reservation h JOIN ride r ON r.id=h.ride_id
                             JOIN synthetic_dispatch_context c ON c.ride_id=r.id
                             LEFT JOIN fixture_ride_itinerary t ON t.ride_id=r.id
                             LEFT JOIN synthetic_assignment_snapshot a ON a.reservation_id=h.id
                             LEFT JOIN fixture_passenger_readiness f ON f.reservation_id=a.reservation_id
                               AND f.ride_version=r.version AND r.status IN ('ASSIGNED_TEST','ARRIVED_TEST')
                             WHERE h.driver_id=%s AND h.status='HELD_TEST'
                             UNION ALL
                             SELECT r.id,r.status,r.version,r.window_start,r.window_end,r.seats,
                                    c.pickup_catalog,o.fare_cents,t.dropoff_catalog,
                                    false,NULL::text,NULL::timestamptz,1 AS priority
                             FROM invitation i JOIN ride r ON r.id=i.ride_id
                             JOIN offer o ON o.ride_id=i.ride_id AND o.ride_version=i.ride_version
                                 AND o.driver_id=i.driver_id
                             JOIN synthetic_dispatch_context c ON c.ride_id=r.id
                             LEFT JOIN fixture_ride_itinerary t ON t.ride_id=r.id
                             WHERE i.driver_id=%s AND r.status='REQUESTED' AND i.ride_version=r.version
                               AND i.expires_at>clock_timestamp() AND o.expires_at>clock_timestamp()
                               AND NOT EXISTS (SELECT 1 FROM invitation_decline x WHERE x.ride_id=i.ride_id
                                 AND x.ride_version=i.ride_version AND x.driver_id=i.driver_id)
                           ) active ORDER BY priority,window_start,id LIMIT %s""",(actor,actor,limit+1))
            rows=cur.fetchall()
        return {"rides":[self._driver_ride_view(row) for row in rows[:limit]],
                "truncated":len(rows)>limit,"synthetic":True}

    def _driver_ride(self, token, ride):
        # Only the current actively invited or held driver (or the driver who
        # completed this ride) can inspect it. No new context on a completed ride.
        with self._db.transaction() as cur:
            _, role, actor = _principal(cur,_digest(token))
            if role != "driver":
                raise ReservationError("FORBIDDEN")
            cur.execute("""SELECT r.id,r.status,r.version,r.window_start,r.window_end,r.seats,
                        c.pickup_catalog,COALESCE(h.fare_cents,o.fare_cents),
                        CASE WHEN r.status='COMPLETED_TEST' THEN NULL ELSE t.dropoff_catalog END,
                        a.reservation_id IS NOT NULL,f.state,f.updated_at
                        FROM ride r JOIN synthetic_dispatch_context c ON c.ride_id=r.id
                        LEFT JOIN fixture_ride_itinerary t ON t.ride_id=r.id
                        LEFT JOIN reservation h ON h.ride_id=r.id AND h.driver_id=%s
                          AND (h.status='HELD_TEST' OR
                               (h.status='COMPLETED_TEST' AND r.status='COMPLETED_TEST'))
                        LEFT JOIN synthetic_assignment_snapshot a ON a.reservation_id=h.id AND h.status='HELD_TEST'
                        LEFT JOIN fixture_passenger_readiness f ON f.reservation_id=a.reservation_id
                          AND f.ride_version=r.version AND r.status IN ('ASSIGNED_TEST','ARRIVED_TEST')
                        LEFT JOIN offer o ON o.ride_id=r.id AND o.driver_id=%s
                          AND r.status='REQUESTED' AND o.ride_version=r.version
                          AND o.expires_at>clock_timestamp()
                        WHERE r.id=%s AND (
                          (r.status='REQUESTED' AND EXISTS (SELECT 1 FROM invitation i
                            WHERE i.ride_id=r.id AND i.ride_version=r.version AND i.driver_id=%s
                              AND i.expires_at>clock_timestamp()
                              AND NOT EXISTS (SELECT 1 FROM invitation_decline x WHERE x.ride_id=i.ride_id
                                AND x.ride_version=i.ride_version AND x.driver_id=i.driver_id)))
                          OR h.id IS NOT NULL)
                        FOR SHARE OF r""",(actor,actor,ride,actor))
            row = cur.fetchone()
            if row is None:
                raise ReservationError("NOT_FOUND")
            vehicle = self._assigned_vehicle(cur, ride, actor)
        return {**self._driver_ride_view(row), "assigned_vehicle": vehicle}

    def _driver_vehicles(self, token):
        with self._db.transaction() as cur:
            _, role, actor = _principal(cur, _digest(token))
            if role != "driver":
                raise ReservationError("FORBIDDEN")
            cur.execute("""SELECT id,seat_capacity FROM synthetic_vehicle
                           WHERE driver_id=%s AND ready AND verified_until>clock_timestamp()
                             AND driver_dispatch_blocked(driver_id,id) IS FALSE
                           ORDER BY id LIMIT 32""", (actor,))
            result = [{"vehicle_id": str(v), "seats": s} for v,s in cur.fetchall()]
        return {"vehicles": result, "synthetic": True}


# The startup factory is a distinct, server-only protected core-test profile.
# It cannot select the #177 STAGING/PRODUCTION parity runtime or the SQLite
# preview. Shared staging.py must explicitly opt into this factory later.
PREVIEW_PROFILE = "postgres-core-test"
FIXTURE_ROLES = MappingProxyType({
    "rider_one": "passenger", "rider_two": "passenger",
    "driver_one": "driver", "driver_two": "driver",
})
STAFF_FIXTURE_ROLES = MappingProxyType({
    "staff_lead": "LEAD", "staff_support": "SUPPORT", "staff_operations": "OPERATIONS",
    "staff_treasurer": "TREASURER", "staff_auditor": "AUDITOR",
})
_SCHEMA = re.compile(r"rg_test_preview_[a-z0-9_]{1,30}")


class PreviewStartupError(ValueError):
    """Bounded, non-secret startup failure; no original connection details."""


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError()
        result[key] = value
    return result


def _fixture_passwords(raw, expected):
    if not isinstance(raw, str) or len(raw) > 4096:
        raise ValueError()
    passwords = json.loads(raw, object_pairs_hook=_unique_object)
    if type(passwords) is not dict or set(passwords) != set(expected):
        raise ValueError()
    for password in passwords.values():
        if type(password) is not str or not 24 <= len(password) <= 128:
            raise ValueError()
        pilot_accounts.password(password)
    if len(set(passwords.values())) != len(expected):
        raise ValueError()
    return passwords


# --- #253 Railway private network ------------------------------------------------------------------
NETWORKS = ("loopback", "railway-private")
RELEASE_APPROVAL = "reviewed-protected-preview"
_INTERNAL_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.railway\.internal")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_ENVIRONMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}")
# Railway's private network: RFC 1918, RFC 6598 shared space and IPv6 unique-local. Nothing else.
_PRIVATE_NETS = tuple(ipaddress.ip_network(n) for n in
                      ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7"))
# Refused alongside the railway-private profile: production switches, the CIDR model (#253 rev. 2),
# the SQLite profile's settings and container-local's port flag.
_RAILWAY_REFUSED = ("RIDEGURU_MODE", "PRODUCTION_ENABLED", "STAGING_PROXY_CIDR", "STAGING_TEST_PASSWORDS",
                    "STAGING_DATA_DIR", "STAGING_LOCAL_PORT_ONLY")


def _resolve(host):
    """Every address the name resolves to. Module-level so tests can inject a resolver."""
    return [info[4][0] for info in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)]


def _private_address(host):
    """Resolve once; every answer must be private. Returns the address to pin (IPv4 preferred)."""
    try:
        answers = [ipaddress.ip_address(a.split("%", 1)[0]) for a in _resolve(host)]
    except (OSError, ValueError):
        raise PreviewStartupError("PREVIEW_NETWORK_REJECTED") from None
    if not answers or any(not any(ip.version == n.version and ip in n for n in _PRIVATE_NETS) for ip in answers):
        raise PreviewStartupError("PREVIEW_NETWORK_REJECTED")
    return str(sorted(answers, key=lambda ip: ip.version)[0])


def _release_interlock(env):
    """The release steward's approval, bound to the exact running commit (Railway sets
    RAILWAY_GIT_COMMIT_SHA for GitHub deployments), never in a production-named environment."""
    commit, running = env.get("STAGING_RELEASE_COMMIT", ""), env.get("RAILWAY_GIT_COMMIT_SHA", "")
    name = env.get("RAILWAY_ENVIRONMENT_NAME", "")
    if (env.get("STAGING_RELEASE_APPROVED") != RELEASE_APPROVAL or not _COMMIT.fullmatch(commit)
            or not isinstance(running, str) or not compare_digest(commit.encode(), running.encode())
            or not _ENVIRONMENT.fullmatch(name) or "prod" in name.casefold()):
        raise ValueError()


@dataclass(frozen=True, repr=False)
class PreviewSettings:
    schema: str
    dsn: str
    redis_port: int
    redis_password: str
    pickup_key: bytes
    passwords: object
    staff_passwords: object
    network: str = "loopback"
    redis_host: str = "127.0.0.1"

    @classmethod
    def load(cls, env):
        try:
            if env.get("STAGING_DATA_PROFILE") != PREVIEW_PROFILE:
                raise ValueError()
            network = env.get("STAGING_PG_NETWORK", "loopback")
            mode = env.get("STAGING_MODE", "local")
            secrets_ = []
            if network == "loopback":
                if mode not in ("local", "container-local"):
                    raise ValueError()
                if mode == "container-local" and env.get("STAGING_LOCAL_PORT_ONLY") != "yes":
                    raise ValueError()
                # No release flags, parity mode, ordinary staging credentials or
                # ambient libpq settings can be mixed into this profile.
                if any(k in env for k in ("RIDEGURU_MODE", "STAGING_RELEASE_APPROVED",
                                          "STAGING_PROXY_CIDR", "STAGING_TEST_PASSWORDS",
                                          "STAGING_DATA_DIR", "STAGING_PG_REDIS_HOST", "STAGING_ACCESS_CODE",
                                          "STAGING_RELEASE_COMMIT")) or any(k.startswith("PG") for k in env):
                    raise ValueError()
                redis_host = "127.0.0.1"
            elif network == "railway-private":
                # #253: only behind the application's own authenticated ingress, with the commit-bound
                # release interlock. No CIDR, no production switch, no ambient libpq settings.
                if mode != "railway-edge" or any(k in env for k in _RAILWAY_REFUSED) or any(
                        k.startswith("PG") for k in env):
                    raise ValueError()
                _release_interlock(env)
                redis_host = env["STAGING_PG_REDIS_HOST"]
                if not isinstance(redis_host, str) or not _INTERNAL_HOST.fullmatch(redis_host):
                    raise ValueError()
                secrets_.append(staging_gate.code(env["STAGING_ACCESS_CODE"]))
            else:
                raise ValueError()
            schema = env["STAGING_PG_SCHEMA"]
            dsn = env["STAGING_PG_DSN"]
            redis_port = env["STAGING_PG_REDIS_PORT"]
            redis_password = env["STAGING_PG_REDIS_PASSWORD"]
            key = env["STAGING_PG_PICKUP_KEY"]
            if (not _SCHEMA.fullmatch(schema) or not isinstance(dsn, str) or not 1 <= len(dsn) <= 2048
                    or not re.fullmatch(r"[0-9]{1,5}", redis_port) or not 1 <= int(redis_port) <= 65535
                    or not isinstance(redis_password, str) or not 24 <= len(redis_password) <= 128
                    or not re.fullmatch(r"[a-fA-F0-9]{64}", key)):
                raise ValueError()
            passwords = _fixture_passwords(env["STAGING_PG_TEST_PASSWORDS"], FIXTURE_ROLES)
            staff_passwords = {}
            if "STAGING_PG_STAFF_TEST_PASSWORDS" in env:
                staff_passwords = _fixture_passwords(env["STAGING_PG_STAFF_TEST_PASSWORDS"], STAFF_FIXTURE_ROLES)
            if set(staff_passwords.values()) & {redis_password, *passwords.values()}:
                raise ValueError()
            # The access code is distinct from every other secret.
            if set(secrets_) & {redis_password, key, *passwords.values(), *staff_passwords.values()}:
                raise ValueError()
            return cls(schema, dsn, int(redis_port), redis_password, bytes.fromhex(key),
                       MappingProxyType(passwords), MappingProxyType(staff_passwords), network, redis_host)
        except (KeyError, TypeError, ValueError, Problem, RecursionError):
            raise PreviewStartupError("PREVIEW_CONFIG_REJECTED") from None


def _pg_parameters(dsn, network="loopback"):
    # Parse via libpq, then rebuild from a positive allowlist. Never forward
    # hostaddr, service, options, multiple hosts, or ambient credential files.
    from psycopg.conninfo import conninfo_to_dict
    params = conninfo_to_dict(dsn)
    if network == "railway-private":
        # #253: exactly one *.railway.internal host, resolved once to private addresses only and
        # pinned; TLS required or explicitly off, never a silent downgrade (prefer/allow).
        host, sslmode = params.get("host"), params.get("sslmode", "require")
        if (set(params) - {"host", "port", "dbname", "user", "password", "sslmode"}
                or not isinstance(host, str) or not _INTERNAL_HOST.fullmatch(host)
                or params.get("dbname") != "rideguru_test" or params.get("user") != "rideguru_test"
                or not params.get("password") or sslmode not in ("require", "disable")
                or not re.fullmatch(r"[0-9]{1,5}", params.get("port", "5432"))
                or not 1 <= int(params.get("port", "5432")) <= 65535):
            raise PreviewStartupError("PREVIEW_DATABASE_REJECTED")
        return dict(host=host, hostaddr=_private_address(host), port=int(params.get("port", "5432")),
                    dbname="rideguru_test", user="rideguru_test", password=params["password"], sslmode=sslmode,
                    connect_timeout=5)
    if network != "loopback":
        raise PreviewStartupError("PREVIEW_DATABASE_REJECTED")
    if (set(params) - {"host", "port", "dbname", "user", "password", "sslmode"}
            or params.get("host") not in ("localhost", "127.0.0.1")
            or params.get("dbname") != "rideguru_test" or params.get("user") != "rideguru_test"
            or not params.get("password") or params.get("sslmode", "disable") != "disable"
            or not re.fullmatch(r"[0-9]{1,5}", params.get("port", "5432"))
            or not 1 <= int(params.get("port", "5432")) <= 65535):
        raise PreviewStartupError("PREVIEW_DATABASE_REJECTED")
    return dict(host="127.0.0.1", port=int(params.get("port", "5432")), dbname="rideguru_test",
                user="rideguru_test", password=params["password"], sslmode="disable", connect_timeout=5)


def _fixture_id(schema, name):
    return str(uuid5(NAMESPACE_URL, f"rideguru:protected-preview:{schema}:fixture:{name}"))


def _schema_marker(settings):
    # Bind the durable schema to the exact stable pickup key, without storing
    # the key itself. It must be generated randomly and kept server-side.
    prefix = "rideguru-protected-pg-core-v1-staff:" if settings.staff_passwords else "rideguru-protected-pg-core-v1:"
    return prefix + sha256(settings.pickup_key).hexdigest()


def _schema_info(cur, schema):
    cur.execute("""SELECT pg_catalog.obj_description(oid,'pg_namespace'),
                          pg_catalog.pg_get_userbyid(nspowner)=current_user
                   FROM pg_catalog.pg_namespace WHERE nspname=%s""", (schema,))
    return cur.fetchone()


def _verify_fixtures(db, settings):
    expected = {name: _fixture_id(db.schema, name) for name in FIXTURE_ROLES}
    with db.transaction() as cur:
        cur.execute("SELECT username,role,rider_id,driver_id,salt,password_hash,disabled FROM pilot_principal WHERE role <> 'staff'")
        rows = cur.fetchall()
        if len(rows) != len(expected) or {r[0] for r in rows} != set(expected):
            raise PreviewStartupError("PREVIEW_FIXTURE_MISMATCH")
        for name, role, rider, driver, salt, password_hash, disabled in rows:
            if (role != FIXTURE_ROLES[name] or disabled
                    or str(rider if role == "passenger" else driver) != expected[name]
                    or not pilot_accounts.matches(settings.passwords[name], {"salt":salt,"password_hash":password_hash})):
                raise PreviewStartupError("PREVIEW_FIXTURE_MISMATCH")
        for table, role in (("rider","passenger"),("driver","driver")):
            cur.execute(f"SELECT id FROM {table}")
            if {str(row[0]) for row in cur.fetchall()} != {expected[n] for n in expected if FIXTURE_ROLES[n]==role}:
                raise PreviewStartupError("PREVIEW_FIXTURE_MISMATCH")
        cur.execute("SELECT id,driver_id FROM synthetic_vehicle")
        if {(str(v),str(d)) for v,d in cur.fetchall()} != {
                (_fixture_id(db.schema,n+":vehicle"),expected[n]) for n in expected if FIXTURE_ROLES[n]=="driver"}:
            raise PreviewStartupError("PREVIEW_FIXTURE_MISMATCH")
        _verify_staff_fixtures(cur, settings.staff_passwords)


def _verify_staff_fixtures(cur, passwords):
    if not passwords:
        cur.execute("SELECT 1 FROM pilot_principal WHERE role='staff' LIMIT 1")
        if cur.fetchone() is not None:
            raise PreviewStartupError("PREVIEW_FIXTURE_MISMATCH")
        return
    cur.execute("""SELECT p.username,p.salt,p.password_hash,p.disabled,m.status,g.role,
                          a.after->>'role'
                   FROM pilot_principal p
                   LEFT JOIN staff_member m ON m.principal_id=p.id
                   LEFT JOIN staff_role_grant g ON g.principal_id=p.id AND g.ended_at IS NULL
                   LEFT JOIN staff_audit a ON a.target_id=p.id AND a.action='staff.setup' AND a.actor_id IS NULL
                   WHERE p.role='staff'""")
    rows = cur.fetchall()
    if len(rows) != len(passwords) or {row[0] for row in rows} != set(passwords):
        raise PreviewStartupError("PREVIEW_FIXTURE_MISMATCH")
    for name, salt, password_hash, disabled, status, role, setup_role in rows:
        valid_grant = role is None if status == "REMOVED" else bool(capabilities(role))
        if (setup_role != STAFF_FIXTURE_ROLES[name] or status not in ("ACTIVE", "SUSPENDED", "REMOVED")
                or disabled != (status != "ACTIVE") or not valid_grant
                or not pilot_accounts.matches(passwords[name], {"salt": salt, "password_hash": password_hash})):
            raise PreviewStartupError("PREVIEW_FIXTURE_MISMATCH")


def _bootstrap_schema(db, settings, preview, *, cache_empty):
    # Hold a bounded session advisory lock while the existing migration and
    # fixture provisioning commands run on their own fresh transactions.
    # Never adopt a partially initialized schema or delete one on failure.
    guard = db.connect()
    try:
        guard.autocommit = True
        with guard.cursor() as cur:
            cur.execute("SELECT current_database(), current_user")
            if cur.fetchone() != ("rideguru_test","rideguru_test"):
                raise PreviewStartupError("PREVIEW_DATABASE_REJECTED")
            cur.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 202))", (db.schema,))
            if not cur.fetchone()[0]:
                raise PreviewStartupError("PREVIEW_BOOTSTRAP_BUSY")
            cur.execute("""SELECT 1 FROM pg_catalog.pg_extension e JOIN pg_catalog.pg_namespace n
                        ON n.oid=e.extnamespace WHERE e.extname='btree_gist' AND n.nspname='public'""")
            if cur.fetchone() is None:
                raise PreviewStartupError("PREVIEW_EXTENSION_REQUIRED")
            existing = _schema_info(cur, db.schema)
            if existing is not None and existing != (_schema_marker(settings),True):
                raise PreviewStartupError("PREVIEW_SCHEMA_UNRECOGNIZED")
            if existing is None and not cache_empty:
                raise PreviewStartupError("PREVIEW_CACHE_NAMESPACE_OCCUPIED")
            if existing is not None:
                _verify_fixtures(db, settings)
            db.migrate()  # checks exact ordered checksums; extension preinstalled
            if existing is None:
                with db.transaction() as seed:
                    for name, role in FIXTURE_ROLES.items():
                        actor = _fixture_id(db.schema,name)
                        if role == "passenger":
                            seed.execute("INSERT INTO rider(id) VALUES (%s)", (actor,))
                        else:
                            seed.execute("""INSERT INTO driver(id,eligible,verified_until,available_from,available_until,seat_capacity)
                                         VALUES (%s,true,clock_timestamp()+interval '30 days',
                                         clock_timestamp()-interval '1 hour',clock_timestamp()+interval '30 days',4)""", (actor,))
                            seed.execute("""INSERT INTO synthetic_vehicle(id,driver_id,seat_capacity,ready,verified_until)
                                         VALUES (%s,%s,4,true,clock_timestamp()+interval '30 days')""",
                                         (_fixture_id(db.schema,name+":vehicle"),actor))
                for name, role in FIXTURE_ROLES.items():
                    preview._rides.provision_test_account(name,settings.passwords[name],role,_fixture_id(db.schema,name))
                for name, password in settings.staff_passwords.items():
                    preview._staff.provision_test_member(name, password, STAFF_FIXTURE_ROLES[name])
                _verify_fixtures(db, settings)
                # Completion marker is written last. Values are constrained
                # by the schema regex and a fixed prefix + hexadecimal digest.
                cur.execute(f"""COMMENT ON SCHEMA "{db.schema}" IS '{_schema_marker(settings)}'""")
    finally:
        guard.close()


def _migration_names():
    from .postgres_reservations import MIGRATIONS
    return sorted(p.name for p in Path(MIGRATIONS).glob("*.sql"))


def _role_privileges(cur):
    """The connected role's elevated rights; all must be false for railway-private (#253)."""
    cur.execute("""SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls
                   FROM pg_catalog.pg_roles WHERE rolname = current_user""")
    return tuple(cur.fetchone() or (True,))


class PreviewRuntime:
    """Ready local composition and redacted DB-only readiness; no listener."""
    HEALTH_CACHE_S = 2.0

    def __init__(self, preview, client, schema_marker, network="loopback"):
        self.preview = preview
        self._client = client
        self._marker = schema_marker
        self.network = network
        self._migrations = _migration_names()
        self._health = (0.0, False)
        self._health_lock = threading.Lock()

    def ready(self):
        try:
            db = self.preview._db
            with db.transaction() as cur:
                if _schema_info(cur, db.schema) != (self._marker,True):
                    return False
                cur.execute("SELECT count(*) FROM pilot_principal")
                fixtures = cur.fetchone()[0] == len(FIXTURE_ROLES) + (len(STAFF_FIXTURE_ROLES) if self.preview.staff_enabled else 0)
                if self.network == "railway-private" and fixtures:
                    # #253: the applied migration set is exactly the shipped one.
                    cur.execute("SELECT name FROM schema_migration ORDER BY name")
                    fixtures = [r[0] for r in cur.fetchall()] == self._migrations
            if self.network == "railway-private" and fixtures:
                return bool(self._client.ping())     # Redis too; after, never inside, the DB transaction
            return fixtures
        except Exception:
            return False  # no database details or false healthy fallback

    def ready_cached(self):
        """For the unauthenticated railway-edge health check: at most one real check per 2 s, so a
        flood of /health cannot become database or Redis load."""
        with self._health_lock:
            at, value = self._health
            now = time.monotonic()
            if now - at >= self.HEALTH_CACHE_S:
                value = self.ready()
                self._health = (time.monotonic(), value)
            return value

    def close(self):
        self._client.close()


def _load_map_places(preview):
    """With a local map dataset configured, make its gazetteer the active one (once per dataset)."""
    from .houston_map import MapUnavailable, current
    try:
        ds = current()
    except MapUnavailable:
        return False            # map features answer UNAVAILABLE; booking by service area still works
    loaded = load_places(preview._db, ds)
    # Build the road snap grid, graph and tile index off the request path, so the first passenger
    # does not wait for them. Read-only work on the immutable dataset; a failure only means it
    # happens on first use instead.
    map_warm.clear()
    threading.Thread(target=_warm_map, args=(ds,), name="map-warm", daemon=True).start()
    return loaded


def _tiles_for(ds):
    from .houston_map.tiles import Tiles
    with _tiles_lock:
        tiles = _tiles.get(ds.id)
        if tiles is None:
            _tiles.clear()
            tiles = _tiles[ds.id] = Tiles(ds)
        return tiles


def _warm_map(ds):
    try:
        ds.graph()
        ds.grid()
        tiles = _tiles_for(ds)
        if tiles._index is None:
            with tiles._lock:
                if tiles._index is None:
                    tiles._build_index()
        # City-wide zooms are the slowest tiles to cut and the first a passenger sees.
        from .houston_map.tiles import lonlat_to_tile
        w, s_, e, n = ds.bbox
        for z in range(8, 13):
            x0, y0 = map(int, lonlat_to_tile(w, n, z))
            x1, y1 = map(int, lonlat_to_tile(e, s_, z))
            for x in range(x0, x1 + 1):
                for y in range(y0, y1 + 1):
                    tiles.tile(z, x, y)
                    time.sleep(0.01)             # yield to requests between tiles
    except Exception:
        pass
    finally:
        map_warm.set()


_TILE = re.compile(r"/map/tiles/([0-9]{1,2})/([0-9]{1,6})/([0-9]{1,6})\.mvt")
_GLYPH = re.compile(r"/map/fonts/(Inter-Regular|Inter-Medium)(?:,[A-Za-z-]{1,40})?/((?:0|256|8192)-(?:255|511|8447))\.pbf")
_MAP_FILES = {"/vendor/maplibre-gl/maplibre-gl.mjs", "/vendor/maplibre-gl/maplibre-gl-worker.mjs",
              "/vendor/maplibre-gl/maplibre-gl.css", "/vendor/maplibre-gl/LICENSE.txt", "/map/fonts/LICENSE.txt",
              "/map/passenger-map.mjs"}
_tiles = {}
_tiles_lock = threading.Lock()
map_warm = threading.Event()     # set once the background warm-up has finished (or failed)


def _map_get(handler, path):
    """Same-origin map files: the vendored renderer, label glyphs and vector tiles from the local dataset."""
    from urllib.parse import unquote
    from . import map_assets
    from .houston_map import MapUnavailable, current
    web = Path(__file__).resolve().parents[1] / "web"
    if path in _MAP_FILES:
        if path == "/map/fonts/LICENSE.txt":
            return handler.respond(200, (web / "map" / "fonts" / "LICENSE.txt").read_bytes(), "text/plain; charset=utf-8")
        status, headers, data = map_assets.asset(path)
        return handler.respond(status, data, headers["Content-Type"],
                               csp=headers.get("Content-Security-Policy", "default-src 'none'"))
    glyph = _GLYPH.fullmatch(unquote(path))
    if glyph:
        return handler.respond(200, (web / "map" / "fonts" / glyph[1] / f"{glyph[2]}.pbf").read_bytes(),
                               "application/x-protobuf")
    tile = _TILE.fullmatch(path)
    if tile:
        try:
            ds = current()
        except MapUnavailable as exc:
            raise Problem(503, exc.reason)
        z, x, y = int(tile[1]), int(tile[2]), int(tile[3])
        if not (8 <= z <= 16 and x < 2 ** z and y < 2 ** z):
            raise Problem(404, "No tile")
        data = _tiles_for(ds).tile(z, x, y)
        if data is None:                     # inside the tile grid, outside the dataset: nothing drawn there
            return handler.respond(204, b"", "application/vnd.mapbox-vector-tile")
        return handler.respond(200, data, "application/vnd.mapbox-vector-tile")
    return None


def open_preview_runtime(env):
    """Validate before connecting; no implicit SQLite or remote profile.

    A failure after fresh schema creation leaves an unmarked isolated schema
    for the operator to inspect. Restart accepts only a complete marked
    schema with the same secrets and exact fixture identity set.
    """
    settings = PreviewSettings.load(env)
    client = None
    try:
        # psycopg uses process env as well as the passed configuration.
        if any(k.startswith("PG") for k in os.environ):
            raise PreviewStartupError("PREVIEW_CONFIG_REJECTED")
        import psycopg
        import redis
        params = _pg_parameters(settings.dsn, settings.network)
        def connect():
            return psycopg.connect(**params)
        private = settings.network == "railway-private"
        if private:
            # #253: a least-privilege role only, checked before any schema work.
            with connect() as conn, conn.cursor() as cur:
                if any(_role_privileges(cur)):
                    raise PreviewStartupError("PREVIEW_DATABASE_REJECTED")
        redis_host = _private_address(settings.redis_host) if private else "127.0.0.1"
        if private:
            # Redis must refuse a client without the password.
            probe = redis.Redis(host=redis_host, port=settings.redis_port, db=0, socket_timeout=2,
                                socket_connect_timeout=2)
            try:
                probe.ping()
                raise PreviewStartupError("PREVIEW_CACHE_UNPROTECTED")
            except (redis.exceptions.AuthenticationError, redis.exceptions.ResponseError):
                pass
            except redis.exceptions.ConnectionError:
                raise PreviewStartupError("PREVIEW_CACHE_UNAVAILABLE") from None
            finally:
                probe.close()
        client = redis.Redis(host=redis_host,port=settings.redis_port,db=0,
                             password=settings.redis_password,socket_timeout=2,socket_connect_timeout=2,
                             max_connections=16)
        presence = RedisGeoPresence(client,scope=settings.schema)
        if not client.ping():
            raise PreviewStartupError("PREVIEW_CACHE_UNAVAILABLE")
        cache_empty = not client.exists(*presence.keys)
        preview = PostgresProtectedPreview(connect,settings.schema,presence,pickup_key=settings.pickup_key,
                                           staff_enabled=bool(settings.staff_passwords))
        _bootstrap_schema(preview._db,settings,preview,cache_empty=cache_empty)
        _load_map_places(preview)
        runtime = PreviewRuntime(preview,client,_schema_marker(settings),settings.network)
        if not runtime.ready():
            raise PreviewStartupError("PREVIEW_DATABASE_UNAVAILABLE")
        return runtime
    except Exception as exc:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
        if isinstance(exc, PreviewStartupError):
            raise
        raise PreviewStartupError("PREVIEW_STARTUP_REJECTED") from None


_GATED_PAGES = frozenset({"/", "/app", "/pg-preview", "/workbench", "/driver", "/admin"})
_GATE_PAGE = Path(__file__).resolve().parents[1] / "web" / "gate.html"


def _gate_page(handler, status, error=False):
    html = _GATE_PAGE.read_text(encoding="utf-8")
    if error:
        html = html.replace("<!--gate-error-->", '<p class="error" role="alert">That code was not accepted.</p>', 1)
    return handler.respond(status, html.encode(), "text/html; charset=utf-8")


def _gate(handler):
    """GET shows the gate; POST checks the access code (same-origin is enforced by validate())."""
    if handler.command == "GET":
        _http_body(handler)
        return _gate_page(handler, 200)
    if handler.command != "POST":
        raise Problem(405, "Method not allowed")
    # Shares the global sign-in budget: never keyed by a client address or a forwarded header.
    if not handler.server.login_budget.take():
        raise Problem(429, "Login rate limited")
    length = handler.headers.get("Content-Length", "0")
    if (not re.fullmatch(r"[0-9]{1,3}", length) or not 1 <= int(length) <= 256
            or handler.headers.get_content_type() != "application/x-www-form-urlencoded"):
        raise Problem(400, "Invalid gate request")
    raw = handler.rfile.read(int(length))
    try:
        form = parse_qs(raw.decode("ascii"), keep_blank_values=True, strict_parsing=True, max_num_fields=2)
    except (UnicodeDecodeError, ValueError):
        raise Problem(400, "Invalid gate request") from None
    config = handler.server.config
    submitted = form.get("code", [None])
    if set(form) != {"code"} or len(submitted) != 1 or not staging_gate.accepts(config.gate, submitted[0]):
        return _gate_page(handler, 401, error=True)            # one answer for every failure; nothing logged
    return handler.respond(303, b"", "text/plain; charset=utf-8", location="/",
                           cookie=staging_gate.set_cookie(staging_gate.mint(config.gate, config.host)))


def _http_body(handler):
    length = handler.headers.get("Content-Length","0")
    if not re.fullmatch(r"[0-9]{1,6}",length):
        raise Problem(400,"Invalid body length")
    size = int(length)
    if size > 16384:
        raise Problem(413,"Request too large")
    if handler.command == "GET":
        if size:
            raise Problem(400,"Unexpected body")
        return {}
    if not size or handler.headers.get_content_type() != "application/json":
        raise Problem(415,"JSON object required")
    raw = handler.rfile.read(size)
    if len(raw) != size:
        raise Problem(400,"Incomplete body")
    def invalid_constant(_):
        raise ValueError()
    body = json.loads(raw,object_pairs_hook=_unique_object,parse_constant=invalid_constant)
    if type(body) is not dict:
        raise Problem(400,"JSON object required")
    return body


def serve_preview_request(handler, runtime):
    """Protected PG-only request adapter, for the existing staging Handler.

    This is not a listener or a fallback route. The future staging composition
    must select it once at startup, before SQLite dispatch. Reuses the existing
    local Host/Origin/header validation, budgets, HttpOnly cookie, CSRF marker
    and response headers. No authorization-bearing token in a response body.
    """
    action = None
    try:
        mode = handler.server.config.mode
        edge = mode == "railway-edge"
        if not (mode in ("local","container-local") or (edge and runtime.network == "railway-private")):
            raise Problem(403,"PostgreSQL core preview is local only")
        parts = handler.validate()
        if edge:
            # #253 authenticated ingress. Only readiness and the gate itself answer without a valid gate
            # cookie, and this runs before any session lookup, database or Redis access.
            if handler.command == "GET" and parts.path == "/health" and not parts.query:
                _http_body(handler)
                ready = runtime.ready_cached()
                return handler.respond(200 if ready else 503,{"status":"ok" if ready else "unavailable","synthetic":True})
            if parts.path == "/gate" and not parts.query:
                return _gate(handler)
            if not handler.gate_ok():
                if handler.command == "GET" and parts.path in _GATED_PAGES:
                    return _gate_page(handler, 401)
                raise Problem(401,"GATE_REQUIRED")
        # The vendored MapLibre runtime names its own worker with its version: the one query allowed.
        if parts.query and not (handler.command=="GET" and parts.path=="/vendor/maplibre-gl/maplibre-gl-worker.mjs"
                                and parts.query=="v=6.23.1"):
            raise Problem(400,"Unexpected query")
        body = _http_body(handler)
        path = parts.path
        if handler.command == "GET":
            if path == "/health":
                ready = runtime.ready()
                return handler.respond(200 if ready else 503,{"status":"ok" if ready else "unavailable","synthetic":True})
            if path in ("/","/app","/pg-preview"):
                # #243 map-first passenger app.
                page = Path(__file__).resolve().parents[1]/"web"/"passenger-pg.html"
                return handler.respond(200,page.read_bytes(),"text/html; charset=utf-8")
            if path.startswith(("/map/", "/vendor/maplibre-gl/")):
                served = _map_get(handler, path)
                if served is not None:
                    return served
                raise Problem(404, "Not found")
            if path == "/workbench":
                # The earlier passenger test workbench, kept for its browser acceptance (#215/#218).
                page = Path(__file__).resolve().parents[1]/"web"/"postgres-preview.html"
                return handler.respond(200,page.read_bytes(),"text/html; charset=utf-8")
            if path == "/driver":
                # Claude #210 driver app: same origin, cookie, CSRF and action allowlist.
                page = Path(__file__).resolve().parents[1]/"web"/"driver-pg.html"
                # #249: the driver may opt in to share device location for an assigned trip.
                return handler.respond(200,page.read_bytes(),"text/html; charset=utf-8",geolocation=True)
            if path == "/admin" and runtime.preview.staff_enabled:
                page = Path(__file__).resolve().parents[1]/"web"/"admin-pg.html"
                if not page.is_file():
                    raise Problem(404, "Admin console unavailable")
                return handler.respond(200, page.read_bytes(), "text/html; charset=utf-8")
            raise Problem(403,"Not enabled in PostgreSQL core preview")
        if handler.command != "POST" or not path.startswith("/pg-preview/"):
            raise Problem(403,"Not enabled in PostgreSQL core preview")
        action = path.removeprefix("/pg-preview/")
        if action not in _FIELDS:
            raise Problem(404,"Unknown action")
        if not handler.server.api_budget.take():
            raise Problem(429,"Preview rate limited")
        preview = runtime.preview
        if action == "login":
            if not handler.server.login_budget.take():
                raise Problem(429,"Login rate limited")
            result = preview.execute("login",body)
            token = result["token"]
            old = handler.token()
            if old and old != token:
                try:
                    preview.execute("logout",{},token=old)
                except ReservationError as exc:
                    if exc.code != "UNAUTHENTICATED":
                        raise
            return handler.respond(200,{"role":result["role"],"csrf":handler.marker(token),"synthetic":True},
                                   cookie=handler.cookie(token))
        token = handler.token()
        marker = handler.headers.get("Authorization","")
        if not token or not compare_digest(marker.encode(),("Bearer "+handler.marker(token)).encode()):
            raise Problem(401,"Sign in required")
        result = preview.execute(action,body,token=token)
        if action in _STAFF_FIELDS and len(json.dumps(result, allow_nan=False).encode()) > 262144:
            raise Problem(413, "Staff view too large")
        return handler.respond(200,result,cookie=handler.cookie() if action == "logout" else None)
    except Problem as exc:
        return handler.respond(exc.status,{"error":exc.message})
    except ReservationError as exc:
        code = exc.code if re.fullmatch(r"[A-Z_]{1,48}",exc.code) else "REQUEST_REJECTED"
        if action in _BUSINESS_FIELDS and code not in _BUSINESS_ERRORS:
            code = "REQUEST_REJECTED"
        if action in _STAFF_FIELDS and code not in _STAFF_ERRORS:
            code = "REQUEST_REJECTED"
        if action in _GARAGE_STAFF_FIELDS and code not in _GARAGE_STAFF_ERRORS:
            code = "REQUEST_REJECTED"
        status = {"UNAUTHENTICATED":401,"FORBIDDEN":403,"NOT_FOUND":404,
                  "UNKNOWN_ACTION":404,"DISPATCH_UNAVAILABLE":503,"UNAVAILABLE":503,
                  "TOO_MANY_TRIES":429}.get(code,400 if code.startswith("INVALID_") else 409)
        return handler.respond(status,{"error":code})
    except (ValueError, TypeError, OverflowError, RecursionError, KeyError):
        return handler.respond(400,{"error":"Invalid request"})
    except (OSError, TimeoutError):
        handler.close_connection = True
    except Exception:
        # Includes DB connection/transaction failures. Never log SQL, DSNs,
        # a PIN, raw JSON or a credential; never try the SQLite store.
        return handler.respond(503,{"error":"Synthetic storage unavailable"})
