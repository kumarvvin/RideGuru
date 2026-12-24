# SPDX-License-Identifier: AGPL-3.0-only
"""Build docs/api/app-openapi.json, the contract for the rider and driver apps.

The contract lists every call the phone app at /app makes, with the request
fields it sends and the main fields it reads back. It is the promise the
production backend has to keep so the web app (and later the native apps)
keep working while the server underneath is rebuilt.

    python scripts/build_app_openapi.py          # rewrite the JSON file
    python scripts/build_app_openapi.py --check  # exit 1 if the file is stale

tests/test_app_contract.py checks that the app, the contract and both local
servers agree. Reviewer and operations endpoints are out of scope here.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "api" / "app-openapi.json"

# ---------------------------------------------------------------- schema helpers
S = {"type": "string"}
INT = {"type": "integer"}
BOOL = {"type": "boolean"}
TIME = {"type": "string", "format": "date-time"}
UUID = {"type": "string", "format": "uuid"}
KEY = {"type": "string", "pattern": "^[A-Za-z0-9_-]{8,80}$",
       "description": "Idempotency key. Repeat it to retry safely; reuse with different fields is refused (409)."}
VERSION = {"type": "integer", "minimum": 0, "description": "The version you last saw. A stale version is refused (409)."}
CENTS = {"type": "integer", "minimum": 0}
DATE = {"type": "string", "format": "date"}
STATEMENT_PERIODS = ("week", "month", "quarter", "year", "last-year")  # backend/driver_statement.PERIODS


def enum(*values):
    return {"type": "string", "enum": list(values)}


def nullable(schema):
    return {"anyOf": [schema, {"type": "null"}]}


def array(items):
    return {"type": "array", "items": items}


def ref(name):
    return {"$ref": "#/components/schemas/" + name}


def obj(required=None, optional=None, extra=True):
    required = required or {}
    props = {**required, **(optional or {})}
    out = {"type": "object", "properties": props, "additionalProperties": extra}
    if required:
        out["required"] = list(required)
    return out


CAR_CLASS = enum("SEDAN", "COMFORT", "XL", "SUV", "PREMIUM")
CAR_BODY = enum("SEDAN", "HATCHBACK", "WAGON", "SUV", "MINIVAN", "PICKUP", "COUPE", "CONVERTIBLE", "VAN")
CAR_COLOUR = enum("BLACK", "WHITE", "SILVER", "GRAY", "BLUE", "RED", "GREEN", "BROWN", "BEIGE", "GOLD", "OTHER")
CAR_IN = {"vin": S, "plate": S, "plate_state": S, "county": S, "make": S, "model": S, "model_year": INT, "body": CAR_BODY,
          "doors": INT, "passenger_seats": INT, "exterior_color": CAR_COLOUR, "interior_color": CAR_COLOUR, "interior": S,
          "fuel": S, "title": S, "commercial_markings": BOOL, "wheelchair_ramp": BOOL}
CAR_DOCS = {"registration_until": S, "insurance_until": S, "emissions_until": nullable(S),
            "photos": enum("VALID_TEST_PHOTOS", "BLURRY_TEST_PHOTOS", "MISSING_TEST_PHOTOS")}
FLIGHT_STATUS = enum("SCHEDULED", "DELAYED", "EARLY", "IN_AIR", "LANDED", "AT_GATE", "CANCELLED", "DIVERTED")
FLIGHT_IN = obj({"airline": S, "number": S, "date": S}, {"international": BOOL}, extra=False)
DOC_KIND = enum("DRIVERS_LICENSE", "US_PASSPORT", "US_PASSPORT_CARD", "GREEN_CARD", "EAD", "EAD_RENEWAL_RECEIPT")
WORK_STATUS = enum("US_CITIZEN", "PERMANENT_RESIDENT", "WORK_PERMIT")
ANY_OBJ = {"type": "object"}
MARKETPLACE = enum("OWN_ONLY", "FILL_GAPS")
VEHICLE = enum("SEDAN", "COMFORT", "XL", "SUV", "PREMIUM")
NUM = {"type": "number"}
PAY_WITH = enum("IN_APP", "DIRECT", "EITHER")
DIRECT_METHOD = enum("CASH", "ZELLE", "VENMO", "CASH_APP", "OTHER")
POINT = obj({"lat": {"type": "number", "minimum": -90, "maximum": 90}, "lon": {"type": "number", "minimum": -180, "maximum": 180}},
            {"label": {"type": "string", "maxLength": 160}}, extra=False)
STOP = obj({"kind": enum("FOOD", "GROCERY", "RESTROOM"), "minutes": {"type": "integer", "minimum": 5, "maximum": 30}}, extra=False)

COMPONENTS = {
    "Error": obj({"error": S}),
    "Pricing": obj({"driver_fare_cents": CENTS, "driver_payout_cents": CENTS, "total_cents": CENTS},
                   {"commission_cents": CENTS, "operating_fee_cents": CENTS, "insurance_cents": CENTS, "external_fee_cents": CENTS,
                    "estimated_processing_cents": CENTS, "tax_cents": CENTS, "policy_version": S, "synthetic": BOOL,
                    "collection": enum("IN_APP", "DIRECT"), "app_fee_cents": CENTS, "app_fee_percent": INT, "owed_to_coop_cents": CENTS,
                    "suggested_fare_cents": CENTS, "driver_raise_cents": INT, "shared": BOOL, "riders": INT, "discount_percent": INT, "rate_card_version": S, "fare_policy_version": S,
                    "flash_discount_percent": INT, "regular_total_cents": CENTS}),
    "SavedPlace": obj({"id": UUID, "kind": enum("HOME", "WORK", "OTHER"), "name": S,
                       "point": obj({"lat": {"type": "number"}, "lon": {"type": "number"}, "label": S}),
                       "pickup_note": nullable(S), "version": INT, "updated_at": TIME}),
    "GuestBooking": obj({"id": UUID, "you_are": enum("BOOKER", "TRAVELER"), "status": enum("PENDING", "ACCEPTED", "DECLINED", "REVOKED", "EXPIRED"),
                         "version": INT, "booker_name": S, "traveler_name": S, "pickup_at": TIME, "return_at": nullable(TIME),
                         "vehicle": VEHICLE, "seats": INT, "bags": INT, "pickup_label": nullable(S), "dropoff_label": nullable(S),
                         "price_shown": obj({"vehicle": VEHICLE, "name": S, "suggested_total_cents": INT, "max_total_cents": INT, "round_trip": BOOL}),
                         "expires_at": TIME, "created_at": TIME, "decided_at": nullable(TIME), "share_updates": BOOL,
                         "ride_ids": array(UUID),
                         "rides": array(obj({"status": S, "total_cents": nullable(INT)},
                                            {"ride_id": UUID, "pickup_at": TIME, "driver_first_name": S, "car": nullable(S)}))},
                        {"pickup_note": nullable(S), "synthetic": BOOL}),
    "GuestBookings": obj({"sent": array(ref("GuestBooking")), "received": array(ref("GuestBooking"))}),
    "SavedPlaces": obj({"places": array(ref("SavedPlace")), "max": INT}, {"synthetic": BOOL}),
    "Account": obj({"id": S, "username": S, "role": enum("passenger", "driver", "reviewer"), "synthetic": BOOL},
                   {"display_name": nullable(S)}),
    "Session": obj({"token": S, "account": ref("Account"), "expires_in_seconds": INT}, {"new_account": BOOL}),
    "SignInProviders": obj({"providers": array(obj({"provider": enum("google", "apple"), "label": S, "available": BOOL,
                                                    "mode": enum("SYNTHETIC", "OFF"), "note": S})),
                            "terms_version": S}, {"synthetic": BOOL}),
    "ProviderAttempt": obj({"provider": enum("google", "apple"), "state": S, "nonce": S, "client_id": S, "expires_at": TIME,
                            "mode": enum("SYNTHETIC")}, {"synthetic": BOOL}),
    "ProviderPage": obj({"outcome": enum("AUTHORIZED", "CANCELLED")},
                        {"id_token": S, "user": obj({"name": S}), "synthetic": BOOL}),
    "SignInMethods": obj({"password": BOOL, "text_code": BOOL, "can_unlink": BOOL,
                          "providers": array(obj({"provider": enum("google", "apple"), "account_hint": nullable(S),
                                                  "private_relay": BOOL, "linked_at": TIME}))},
                         {"terms": nullable(obj({"version": S, "accepted_at": TIME})), "display_name": nullable(S), "synthetic": BOOL}),
    "Experience": obj(optional={
        "stops": {**array(STOP), "maxItems": 2},
        "child_seats": {"type": "integer", "minimum": 0},
        "wheelchair_accessible": BOOL,
        "preferred_driver_id": nullable(S),
        "preferred_policy": nullable(S),
    }, extra=False),
    "FlightAdvisory": obj({"status": S, "stale": BOOL, "review_required": BOOL},
                          {"reason": nullable(S), "proposed_pickup_at": nullable(TIME), "driver_feasibility": nullable(S)}),
    "FlightPlan": obj({"ride_id": UUID, "flight_ref": S, "scheduled_at": TIME, "buffer_minutes": INT},
                      {"airport": S, "direction": S, "generation": INT, "review_required": BOOL, "reason": nullable(S),
                       "summary": nullable(ref("FlightAdvisory"))}),
    "Feedback": obj({"ride_id": UUID, "rating": INT, "tags": array(S)}, {"id": UUID, "author_role": S, "created_at": TIME}),
    "SubscriptionDay": obj({"date": S, "trips": INT, "free": BOOL, "dues_cents": CENTS}),
    "Subscription": obj({"per_trip_cents": CENTS, "daily_cap_cents": CENTS, "free_days": INT,
                         "member_since": nullable(S), "free_until": nullable(S), "today": ref("SubscriptionDay"),
                         "last_30_days": obj({"trips": INT, "days_driven": INT, "dues_cents": CENTS}),
                         "recent_days": array(ref("SubscriptionDay")), "total_dues_cents": CENTS},
                        {"policy_version": S, "synthetic": BOOL}),
    "Sharing": obj({"max_stops": INT, "if_no_match": enum("RIDE_ALONE", "CANCEL"),
                    "status": enum("LOOKING", "PROPOSED", "MATCHED", "ASSIGNED", "NO_MATCH", "NO_ANSWER")},
                   {"group_id": UUID, "riders": INT, "your_fare_cents": CENTS, "solo_fare_cents": CENTS, "discount_percent": INT,
                    "extra_minutes_max": INT, "you_said_yes": BOOL, "group_status": S, "answer_by": TIME, "pickup_order": INT}),
    "SharedTrip": obj({"shared_trip_id": UUID, "riders": INT, "direction": S, "from_area": S, "to_area": S,
                       "pickup_window_start": TIME, "pickup_window_end": TIME, "seats": INT, "bags": INT, "vehicle": VEHICLE,
                       "stops": INT, "extra_minutes": INT, "driver_total_cents": CENTS, "solo_fare_cents": CENTS,
                       "driver_payout_cents": CENTS},
                      {"airport": nullable(S), "distance_miles10": INT, "policy_version": S}),
    "FlashListing": obj({"listing_id": UUID, "airport": S, "zone": S, "discount_percent": INT, "until": TIME,
                         "earliest_pickup_at": TIME, "regular_total_cents": CENTS, "flash_total_cents": CENTS},
                        {"vehicle": VEHICLE, "max_seats": INT, "max_bags": INT, "policy_version": S}),
    "MyFlashListing": obj({"listing_id": UUID, "airport": S, "zone": S, "discount_percent": INT, "until": TIME,
                           "status": enum("OPEN", "TAKEN", "ENDED", "EXPIRED"), "offers_sent": INT},
                          {"paused": BOOL, "earliest_pickup_at": TIME, "taken_ride_id": UUID, "driver_fare_cents": CENTS,
                           "policy_version": S}),
    "TripProfile": obj({"profile": enum("PERSONAL", "BUSINESS")}, {"purpose": nullable(S), "company": S, "expense_code": nullable(S),
                        "pay_with": enum("BUSINESS_CARD", "COMPANY_BILLING")}),
    "TravelProfiles": obj({"profiles": array(obj({"kind": enum("PERSONAL", "BUSINESS"), "label": S},
                                                 {"company": S, "expense_code": nullable(S), "pay_with": enum("BUSINESS_CARD", "COMPANY_BILLING")})),
                           "default": enum("PERSONAL", "BUSINESS"),
                           "rewards": obj({"points": INT, "completed_rides": INT, "note": S}), "policy_version": S}),
    "BusinessStatement": obj({"period": S, "from": DATE, "to": DATE, "total_cents": CENTS, "tip_cents": CENTS, "policy_version": S,
                              "paid_cents": CENTS, "outstanding_cents": CENTS,
                              "rides": array(obj({"date": DATE, "ride_id": UUID, "invoice_number": S, "from_area": S, "to_area": nullable(S),
                                                  "total_cents": CENTS, "tip_cents": CENTS, "tax_cents": CENTS, "purpose": nullable(S), "payment_status": enum("PAID", "PENDING", "REFUNDED"),
                                                  "company": nullable(S), "expense_code": nullable(S), "pay_with": nullable(S)}))}),
    "QuoteOption": obj({"vehicle": VEHICLE, "seats": INT, "bags": INT, "suggested_fare_cents": CENTS,
                        "suggested_total_cents": CENTS, "max_total_cents": CENTS},
                       {"book_now_total_cents": CENTS, "name": S, "drivers_available": INT, "pickup_eta_min": nullable(INT)}),
    "Quote": obj({"pickup": POINT, "dropoff": POINT, "from_area": S, "to_area": S, "direction": enum("TO_AIRPORT", "FROM_AIRPORT", "CITY"),
                  "distance_miles10": INT, "duration_min": INT, "book_now_available": BOOL, "options": array(ref("QuoteOption"))},
                 {"airport": nullable(S), "rate_card_version": S, "policy_version": S, "notice": S, "distance_source": enum("ROAD", "STRAIGHT_LINE"),
                  "route_shape": nullable(array(array(NUM))), "duration_traffic_min": INT, "traffic": enum("FREE", "LIGHT", "HEAVY"),
                  # #140: the service rules version this quote follows, and car types not offered right now (with why)
                  "service_policy_version": S,
                  "unavailable_classes": array(obj({"vehicle": VEHICLE, "name": S, "reason": S}))}),
    # Search results from our own server (backend/geocoding.py), in Photon's GeoJSON shape.
    "GeoResults": obj({"type": enum("FeatureCollection"), "features": array(obj(
        {"type": enum("Feature"),
         "geometry": obj({"type": enum("Point"), "coordinates": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}}),
         "properties": obj({"source": enum("photon", "nominatim", "tomtom", "here")},
                           {"housenumber": S, "street": S, "name": S, "city": S, "state": S, "postcode": S, "approximate": BOOL})}))}),
    "TripLink": obj({"token": S, "path": S, "expires_at": TIME, "ends": enum("AT_DROP_OFF")}, {"policy_version": S}),
    "TripLinkStatus": obj({"active": BOOL, "expires_at": nullable(TIME)}, {"policy_version": S}),
    "TripMessage": obj({"id": S, "from": enum("RIDER", "DRIVER"), "kind": enum("TEXT", "CALL"), "text": S, "at": TIME, "mine": BOOL}),
    "TripMessages": obj({"messages": array(ref("TripMessage")), "can_send": BOOL}, {"masked": BOOL, "policy_version": S, "synthetic": BOOL}),
    "MaskedCall": obj({"proxy_number": S, "display_number": S, "valid_until": TIME, "delivery": enum("SANDBOX")},
                      {"policy_version": S, "synthetic": BOOL}),
    "PhoneChallenge": obj({"challenge_id": S, "phone_hint": S, "expires_at": TIME, "new_account": BOOL,
                           "delivery": enum("SANDBOX"), "sandbox_code": S}, {"policy_version": S, "synthetic": BOOL}),
    "SharedPoint": obj({"lat": {"type": "number"}, "lon": {"type": "number"}, "accuracy_m": {"type": "number"},
                        "observed_at": TIME, "source": enum("SIMULATOR", "DEVICE_TEST")}),
    "LocationView": obj({"sharing": BOOL, "sharing_remaining_ms": INT, "fresh_for_ms": INT, "device_enabled": BOOL,
                         "peer_status": enum("FRESH", "STALE_OR_NOT_YET_SHARED", "NOT_SHARED"),
                         "peer_age_seconds": nullable(INT), "peer_location": nullable(ref("SharedPoint"))}),
    "DropoffChange": obj({"status": enum("PREVIEW", "PENDING", "ACCEPTED", "DECLINED", "WITHDRAWN"), "destination": POINT,
                          "destination_zone": S, "distance_miles10": INT, "duration_min": INT, "pricing": ref("Pricing"),
                          "previous_total_cents": INT, "new_total_cents": INT, "difference_cents": INT,
                          "proposed_at": TIME, "answered_at": TIME}),
    "RideExtras": obj({"waiting": obj({"minutes": INT, "free_minutes": INT, "charged_minutes": INT, "cents_per_min": INT, "cents": INT}),
                       "tolls": obj({"status": enum("PROPOSED", "APPROVED", "DECLINED", "NOT_ANSWERED"), "cents": INT, "reported_at": TIME, "answered_at": TIME}),
                       "settled": BOOL, "amount_cents": INT, "card_cost_cents": INT, "total_cents": INT, "method": S,
                       "status": enum("NONE", "DUE", "PAID", "DIRECT"), "paid_at": TIME, "policy_version": S}),
    "DriverBlock": obj({"id": UUID, "driver": S, "blocked_at": TIME, "ride_id": UUID}),
    "EmergencyContact": obj({"id": UUID, "name": S, "number_hint": S, "added_at": TIME}),
    "SosAlert": obj({"id": UUID, "ride_id": UUID, "role": enum("RIDER", "DRIVER"), "status": enum("ACTIVE", "SAFE", "CLOSED_BY_STAFF"),
                     "raised_at": TIME, "closed_at": TIME, "closed_by": S, "ride_status_at_alert": S, "contacts_alerted": INT,
                     "call_911": S, "trip_link_path": S,
                     "sent": array(obj({"to": S, "number_hint": S, "kind": enum("ALERT", "ALL_CLEAR"), "text": S, "at": TIME, "simulated": BOOL}))}),
    "MyCase": obj({"kind": enum("safety", "sos", "support"), "id": UUID, "case_ref": {"type": "string", "pattern": "^CS-[0-9A-F]{8}$"},
                   "category": S, "ride_id": nullable(UUID), "booking_ref": nullable(S), "opened_at": TIME,
                   "status": enum("RECEIVED", "IN_REVIEW", "WAITING_ON_YOU", "WITH_SAFETY_TEAM", "WITH_FINANCE_TEAM", "CLOSED"),
                   "next_step": nullable(S), "closure": nullable(S),
                   "messages": array(obj({"from": enum("RIDEGURU", "YOU"), "text": S, "at": TIME})),
                   "can_reply": BOOL, "reply_options": array(enum("STILL_NEED_HELP", "NO_LONGER_NEEDED")),
                   "version": nullable(INT), "case_actions": array(enum("WITHDRAW", "REOPEN"))}),
    "PickupNote": obj({"text": S, "at": TIME, "version": INT}),
    "Ride": obj(
        {"id": UUID, "status": S, "version": INT, "direction": enum("TO_AIRPORT", "FROM_AIRPORT", "CITY"),
         "pickup_at": TIME, "vehicle": VEHICLE, "seats": INT, "bags": INT, "zone": S},
        {"booking_ref": {"type": "string", "pattern": "^RB-[0-9A-F]{8}$"}, "booked_by_name": S, "guest_booking": UUID, "comfort": ref("Comfort"), "flight": ref("Flight"), "flight_ready_at": TIME, "airport": nullable(S), "destination_zone": S, "distance_miles10": INT, "duration_min": INT,
         "dispatch_status": S, "driver": S, "driver_stage": nullable(S), "passenger_stage": nullable(S),
         "confirmed_pickup_at": TIME, "pickup_change_pending": BOOL, "locked_pricing": ref("Pricing"),
         "pin_status": nullable(S), "pin_expires_at": nullable(TIME),
         "child_seats": INT, "wheelchair_accessible": BOOL, "stops": array(STOP),
         "schedule_conflicts": array({"type": "object"}), "connection_plan": {"type": "object"},
         "trip_points": {"type": "object"}, "next_search_at": TIME, "search_again_available": BOOL,
         "flight_advisory": ref("FlightAdvisory"), "sharing": ref("Sharing"), "completed_at": TIME, "cancellation_fee_status": S,
         "pickup_point": POINT, "dropoff_point": POINT, "price_mode": enum("BOOK_NOW"), "book_now_fare_cents": CENTS,
         "pay_with": PAY_WITH, "collection_status": enum("COLLECTED", "REQUESTED", "PAID"),
         "collected_method": DIRECT_METHOD, "collected_moment": enum("PICKUP", "DROPOFF"), "collected_at": TIME,
         "payment_requested_at": TIME, "paid_at": TIME, "tip": ref("Tip"),
         "trip_profile": ref("TripProfile"), "pickup_note": ref("PickupNote"), "dropoff_change": ref("DropoffChange"), "extras": ref("RideExtras"), "journey": obj({"picked_up_at": TIME, "dropped_off_at": TIME, "ride_minutes": INT, "pickup_on_time": BOOL, "invoice_number": S},
                       {"booked_minutes": nullable(INT), "distance_miles10": nullable(INT)}), "rider_ready": obj({"state": enum("COMING_OUT", "AT_CAR"), "at": TIME}), "car_point": obj({"lat": NUM, "lon": NUM, "source": enum("SIMULATED")}, {"from": obj({"lat": NUM, "lon": NUM})}), "route_shape": array(array(NUM)), "driver_card": ref("DriverCard"), "pickup_eta_min": INT, "dropoff_eta_min": INT, "eta_source": enum("LIVE", "SCHEDULE"), "pickup_eta_status": enum("DELAYED"), "started_at": TIME}),
    # The rider's view of their driver (backend/trip_live.py): synthetic garage car, trips, rating after 3 ratings.
    "DriverCard": obj({"trips_completed": INT, "rating": nullable(NUM), "ratings_count": INT},
                      {"vehicle": obj({"make": S, "model": S, "model_year": INT, "color": S, "plate": S, "body": S}),
                       "vehicle_unavailable": BOOL}),
    "Tip": obj({"amount_cents": CENTS, "card_cost_cents": CENTS, "total_cents": CENTS, "method": enum("IN_APP", "DIRECT"),
                "status": enum("PLANNED", "DUE", "PAID", "DIRECT")},
               {"added_at": TIME, "changed_at": TIME, "paid_at": TIME, "policy_version": S, "synthetic": BOOL}),
    "TipReceipt": obj({"id": UUID, "status": S, "version": INT, "tip": nullable(ref("Tip"))},
                      {"pickup_at": TIME, "recovery_status": S, "schedule_status": S, "cancellation_fee_status": S}),
    # Requests to the driver; never priced or used to choose drivers (backend/comfort.py).
    "Comfort": obj({}, {"quiet": BOOL, "cabin": enum("ANY", "COOL", "WARM"), "luggage_help": BOOL, "pet": BOOL, "extra_trunk": BOOL}, extra=False),
    "Invitation": obj(
        {"invitation_id": UUID, "direction": S, "zone": S, "vehicle": VEHICLE, "seats": INT, "bags": INT,
         "pickup_window_start": TIME, "pickup_window_end": TIME, "expires_at": TIME},
        {"airport": nullable(S), "destination_zone": S, "distance_miles10": INT, "duration_min": INT,
         "approach": obj({"from_area": S, "miles10": INT}),
         "child_seats": INT, "wheelchair_accessible": BOOL, "stops": array(STOP),
         "expected_version": INT, "replacement_driver_fare_cents": CENTS, "connection": enum("RETURN", "SAME_AREA"),
         "my_offer": obj({"offer_id": UUID, "status": S, "driver_fare_cents": CENTS, "expires_at": TIME}),
         "suggested_fare_cents": CENTS, "max_fare_cents": CENTS, "fare_steps_cents": array(CENTS),
         "book_now_fare_cents": CENTS, "collection": enum("IN_APP", "DIRECT"), "flight": ref("Flight"), "comfort": ref("Comfort")}),
    "Offer": obj({"offer_id": UUID, "status": S, "expires_at": TIME, "driver_label": S, "pricing": ref("Pricing")},
                 {"direct_methods": array(DIRECT_METHOD), "saved_driver": BOOL,
                  "driver_rating": nullable(obj({"average10": INT, "count": INT}))}),
    "PaymentSettings": obj({"collect": PAY_WITH, "direct_methods": array(DIRECT_METHOD), "version": INT}, {"policy_version": S}),
    # Driver earnings statement (backend/driver_statement.py): areas only, never addresses.
    "StatementWeek": obj({"week_of": DATE, "trips": INT, "fares_cents": CENTS, "tips_cents": CENTS, "fees_cents": CENTS, "miles10": INT,
                          "receivable_cents": CENTS}),
    "StatementRow": obj({"ride_id": UUID, "date": DATE, "completed_at": TIME, "from_area": S, "to_area": S,
                         "collection": enum("IN_APP", "DIRECT"), "payment_status": enum("PAID", "PENDING", "REFUNDED"), "fare_cents": CENTS, "tip_cents": CENTS, "card_fee_cents": CENTS,
                         "direct_pay_saved_cents": CENTS, "owed_to_coop_cents": CENTS, "miles10": INT, "minutes": INT}),
    "DayRide": obj({"ride_id": UUID, "pickup_at": TIME, "from_area": S, "to_area": S, "status": S},
                   {"direction": nullable(S), "driver_stage": nullable(S), "distance_miles10": nullable(INT), "duration_min": nullable(INT),
                    "driver_take_cents": nullable(CENTS), "collection": S, "conflict": S, "state": enum("CONFIRMED", "OFFER_SENT"),
                    "offer_expires_at": TIME, "leave_at": nullable(TIME), "leave_basis": enum("AFTER_PREVIOUS_RIDE", "UNKNOWN")}),
    "DriverToday": obj({"date": DATE, "synthetic": BOOL,
                        "online": obj({"declared": BOOL, "effective": BOOL, "until": nullable(TIME), "reasons": array(S)}),
                        "earnings": obj({"net_cents": INT, "fares_cents": CENTS, "tips_cents": CENTS, "card_fees_cents": CENTS, "dues_cents": CENTS,
                                         "paid_trips": INT, "pending_trips": INT, "receivable_cents": INT}),
                        "rides": obj({"done": INT, "booked": INT}, {"max": INT}),
                        "current": nullable(ref("DayRide")), "next_pickup": nullable(ref("DayRide")), "schedule": array(ref("DayRide"))}),
    "DriverStatement": obj({"period": enum(*STATEMENT_PERIODS), "from": DATE, "to": DATE, "trips": INT, "miles10": INT, "trip_minutes": INT,
                            "fares_cents": CENTS, "tips_cents": CENTS, "gross_cents": CENTS, "card_fees_cents": CENTS, "dues_cents": CENTS,
                            "net_before_car_costs_cents": INT, "paid_trips": INT, "pending_trips": INT, "receivable_cents": CENTS, "direct_rides": INT, "direct_pay_saved_cents": CENTS,
                            "owed_to_coop_cents": CENTS, "weeks": array(ref("StatementWeek")), "rows": array(ref("StatementRow")),
                            "policy_version": S, "synthetic": BOOL}),
    "Collections": obj({"direct_rides": INT, "collected_directly_cents": CENTS, "owed_to_coop_cents": CENTS,
                        "unconfirmed_direct_rides": INT, "in_app_rides": INT, "in_app_payout_cents": CENTS,
                        "app_fees_cents": CENTS, "unpaid_in_app_rides": INT, "app_fee_percent": INT},
                       {"policy_version": S, "tips_in_app_cents": CENTS, "tips_direct_cents": CENTS, "tipped_rides": INT}),
    "Business": obj({"driver_id": S, "invite_code": S, "enabled": BOOL, "customers": INT, "name": nullable(S),
                     "booking_days": INT, "notice_minutes": INT, "buffer_minutes": INT, "max_rides_per_day": INT,
                     "marketplace": MARKETPLACE, "workdays": array(INT), "start": S, "end": S, "version": INT}),
    "Customer": obj({"rider_id": S, "joined_at": TIME, "rides": INT, "upcoming": INT, "version": INT},
                    {"last_ride_at": nullable(TIME), "note": S, "tags": array(S)}),
    "MyDriver": obj({"driver_id": S, "business_name": S, "booking_days": INT, "notice_minutes": INT, "joined_at": TIME, "rides": INT}),
    "CustomerPage": obj({"customers": array(ref("Customer")), "total": INT, "matched": INT, "next_after": nullable(S)}),
    "RideProposal": obj({"id": UUID, "status": enum("PROPOSED", "AWAITING_PAYMENT", "CONFIRMED", "DECLINED", "WITHDRAWN", "EXPIRED", "UNAVAILABLE"),
                         "origin_id": S, "destination_id": S, "origin_label": S, "destination_label": S, "pickup_at": TIME,
                         "vehicle": S, "seats": INT, "bags": INT, "fare_cents": CENTS, "suggested_cents": CENTS,
                         "expires_at": TIME, "ride_ids": array(UUID), "driver_id": S, "business_name": S, "version": INT},
                        {"rider_id": S, "unavailable_reason": S}),
    "CalendarItem": obj({"kind": enum("RIDE", "DONE", "REQUEST", "PROPOSAL", "BLOCK"), "id": UUID, "start": TIME, "end": TIME, "label": S},
                        {"buffer_end": TIME, "rider_id": S, "status": S, "fare_cents": nullable(CENTS), "own": BOOL,
                         "invitation_id": UUID, "drive_minutes_before": nullable(INT), "conflict": BOOL, "flight": nullable(S), "clipped": BOOL}),
    "Calendar": obj({"enabled": BOOL, "booking_days": INT, "max_rides_per_day": INT, "buffer_minutes": INT,
                     "days": array(obj({"date": S, "working": BOOL, "rides": INT, "items": array(ref("CalendarItem"))},
                                       {"hours": nullable(array(S))}))}),
    "Block": obj({"id": UUID, "start": TIME, "end": TIME, "note": S}),
    "VerificationDocument": obj({"id": UUID, "kind": DOC_KIND, "scenario": S, "checks": ANY_OBJ, "expires_on": nullable(S),
                                 "number_last4": S, "source": enum("SAMPLE"), "scanned_at": TIME}, {"approved": BOOL}),
    "Car": obj({"vin": S, "plate": S, "plate_state": enum("TX"), "county": S, "make": S, "model": S, "model_year": INT,
                "body": CAR_BODY, "doors": INT, "passenger_seats": INT, "exterior_color": CAR_COLOUR, "interior_color": CAR_COLOUR,
                "interior": enum("CLOTH", "LEATHER", "VEGAN_LEATHER"), "fuel": enum("GAS", "HYBRID", "PLUG_IN_HYBRID", "EV"),
                "title": enum("CLEAN", "SALVAGE", "REBUILT", "FLOOD"), "commercial_markings": BOOL, "wheelchair_ramp": BOOL},
               {"vin_source": enum("NHTSA", "TEST", "SAMPLE", "DRIVER"), "trim": nullable(S)}),
    "VinLookup": obj({"vin": S, "found": BOOL, "source": nullable(enum("NHTSA", "TEST", "SAMPLE")), "make": nullable(S), "model": nullable(S),
                      "model_year": nullable(INT), "trim": nullable(S), "body": nullable(CAR_BODY), "doors": nullable(INT),
                      "passenger_seats": nullable(INT), "seat_choices": array(INT), "fuel": nullable(S),
                      "locked": array(S), "note": nullable(S)}),
    "CarClasses": obj({"classes": array(CAR_CLASS), "tiers": array(enum("STANDARD", "BUSINESS", "EXECUTIVE")),
                       "not_eligible": array(S), "upgrades": array(S), "bags_estimate": INT}),
    "Vehicle": obj({"id": S, "status": enum("SUBMITTED", "APPROVED", "NEEDS_CHANGES", "NOT_ELIGIBLE", "PAUSED", "RETIRED"),
                    "active": BOOL, "version": VERSION, "car": ref("Car"), "proposed": ref("CarClasses"),
                    "approved_classes": array(CAR_CLASS), "class_names": array(S),
                    "bags_by_occupied_seats": {"type": "object", "additionalProperties": INT},
                    "documents": obj({}, {"registration_until": S, "insurance_until": S, "emissions_until": nullable(S), "photos": S}),
                    "annual_review_until": nullable(S), "due": array(obj({"what": S, "until": S})),
                    "holds": array(obj({"reason": S, "status": S}, {"at": S, "note": S})), "pending": nullable(obj({"kind": S})),
                    "review": nullable(obj({}, {"by": S, "at": S, "note": S})), "paused_for": array(S)}),
    "VehicleRules": obj({"max_age_years": INT, "oldest_model_year": INT, "min_passenger_seats": INT, "max_passenger_seats": INT,
                         "classes": array(obj({"class": CAR_CLASS, "name": S, "oldest_model_year": INT, "min_passenger_seats": INT, "min_bags": INT})),
                         "tiers": array(obj({"tier": S, "classes": array(CAR_CLASS)})), "emissions_counties": array(S), "upkeep": array(S)}),
    "Verification": obj({"status": enum("NOT_STARTED", "CHECKING", "NEEDS_REVIEW", "ACTIVE", "PAUSED", "NOT_APPROVED"),
                         "work_status": nullable(WORK_STATUS), "documents": {"type": "object", "additionalProperties": ref("VerificationDocument")},
                         "reasons": array(S), "reason_text": array(S), "reminders": array(S), "needs": array(S), "version": INT,
                         "notice": nullable(obj({"sent_at": TIME, "reason": S}, {"final_decision_after": TIME, "by": S})),
                         "dispute": nullable(obj({"message": S, "at": TIME})), "decided_by": nullable(S), "decided_at": nullable(TIME)},
                        {"fixture": BOOL}),
    "ArrivalGuide": obj({"sample": BOOL, "steps": array(S), "meet_at": S, "walk_minutes": INT}, extra=False),
    "Flight": obj({"airline": S, "number": S, "date": S, "airport": S, "terminal": S, "scheduled_arrival": TIME, "estimated_arrival": TIME,
                   "status": FLIGHT_STATUS, "walk_minutes": INT, "international": BOOL, "checked_at": TIME, "tracked": BOOL, "ready_at": TIME,
                   "guide": ref("ArrivalGuide")},
                  {"early_ready_at": TIME, "moved_from": TIME, "clash": BOOL}),
    "FlightLookup": obj({"airline": S, "number": S, "date": S, "airport": S, "terminal": S, "scheduled_arrival": TIME, "estimated_arrival": TIME,
                         "status": FLIGHT_STATUS, "walk_minutes": INT, "international": BOOL, "suggested_pickup_at": TIME, "provider": S,
                         "guide": ref("ArrivalGuide")}),
    "Availability": obj({"available": BOOL, "version": INT}, {"until": nullable(TIME), "effective": BOOL}),
    "ReturnAnchor": obj({"id": UUID, "airport": S, "status": S, "destination_choices": array(S)},
                        {"origin_zone": S, "estimated_airport_arrival": TIME}),
}

RIDE, RIDES = ref("Ride"), array(ref("Ride"))
ANY = {"type": "object"}

# ---------------------------------------------------------------- operations
# (method, path, roles, modes, summary, request body or None, response schema)
#   roles: who calls it ("rider", "driver")
#   modes: "demo" = community_local.py (X-Demo-Actor), "pilot" = pilot_local.py (Bearer token)
R, D, RD = ("rider",), ("driver",), ("rider", "driver")
DEMO, PILOT, BOTH = ("demo",), ("pilot",), ("demo", "pilot")

OPS = [
    # Accounts (signed-in mode only)
    ("POST", "/auth/register", RD, PILOT, "Create a synthetic test account",
     obj({"username": S, "password": S, "role": enum("passenger", "driver")}, extra=False), ref("Account")),
    ("POST", "/auth/login", RD, PILOT, "Sign in and get a bearer token",
     obj({"username": S, "password": S}, extra=False), ref("Session")),
    ("POST", "/auth/phone/start", RD, PILOT, "Ask for a sign-in code for a test phone number (sandbox shows the code)",
     obj({"phone": S}, extra=False), ref("PhoneChallenge")),
    ("POST", "/auth/phone/verify", RD, PILOT, "Sign in (or create an account) with the code",
     obj({"challenge_id": S, "code": S, "role": enum("passenger", "driver")}, extra=False), ref("Session")),
    ("GET", "/auth/providers", RD, PILOT, "Which Google / Apple sign-ins are on (synthetic test providers only)", None, ref("SignInProviders")),
    ("POST", "/auth/provider/start", RD, PILOT, "Start a Google or Apple sign-in: single-use state and nonce",
     obj({"provider": enum("google", "apple"), "purpose": enum("SIGN_IN", "LINK")}, extra=False), ref("ProviderAttempt")),
    ("POST", "/auth/provider/synthetic", RD, PILOT, "The synthetic provider's own page: a test person allows or cancels",
     obj({"provider": enum("google", "apple"), "nonce": S, "test_user": enum("test-rider-1", "test-rider-2", "test-rider-3"),
          "consent": BOOL}, extra=False), ref("ProviderPage")),
    ("POST", "/auth/provider/exchange", RD, PILOT, "Sign in (first time: create a passenger account) with the provider's ID token",
     obj({"provider": enum("google", "apple"), "state": S, "id_token": S},
         {"name": S, "terms_version": S}, extra=False), ref("Session")),
    ("GET", "/auth/me", RD, PILOT, "The signed-in account", None, ref("Account")),
    ("GET", "/auth/methods", RD, PILOT, "Ways this account can sign in", None, ref("SignInMethods")),
    ("POST", "/auth/provider/link", R, PILOT, "Add Google or Apple sign-in (within 10 minutes of signing in)",
     obj({"provider": enum("google", "apple"), "state": S, "id_token": S}, extra=False), ref("SignInMethods")),
    ("POST", "/auth/provider/unlink", R, PILOT, "Remove Google or Apple sign-in (never the last way in)",
     obj({"provider": enum("google", "apple")}, extra=False), ref("SignInMethods")),
    ("POST", "/auth/profile", RD, PILOT, "Change the name shown on the account", obj({"name": S}, extra=False), ref("SignInMethods")),
    ("POST", "/auth/logout", RD, PILOT, "End this session", obj(), ANY),

    # Place search, answered by our server so phones never call a map vendor (backend/geocoding.py)
    ("GET", "/geo/api/", RD, BOTH, "Search for a street, house number or place near Houston (q, at least 3 characters)", None, ref("GeoResults")),
    ("GET", "/geo/reverse", RD, BOTH, "The nearest street or place to a point (lat, lon)", None, ref("GeoResults")),

    # Rider: booking and offers
    ("POST", "/quotes", R, BOTH, "Prices for each car type between any two points, before booking",
     obj({"pickup": POINT, "dropoff": POINT, "pickup_at": nullable(TIME)}, extra=False), ref("Quote")),
    ("POST", "/itineraries", R, BOTH, "Book a one-way or round trip in one step: send origin_id and destination_id (test places) or origin and destination (any two points)",
     obj({"request_id": KEY, "pickup_at": TIME, "return_at": nullable(TIME),
          "vehicle": VEHICLE, "seats": {"type": "integer", "minimum": 1}, "bags": {"type": "integer", "minimum": 0}},
         {"origin_id": S, "destination_id": S, "origin": POINT, "destination": POINT,
          "experience": ref("Experience"), "price_mode": enum("OFFERS", "BOOK_NOW"), "pay_with": PAY_WITH,
          "driver_id": S, "driver_policy": enum("ONLY", "FIRST"), "flight": FLIGHT_IN, "comfort": ref("Comfort"),
          "trip_profile": obj({"profile": enum("PERSONAL", "BUSINESS"), "purpose": nullable(S)}, extra=False),
          "pickup_note": nullable(S)}, extra=False),
     obj({"id": UUID, "ride_ids": array(UUID)})),
    ("GET", "/requests", R, BOTH, "The rider's rides", None, RIDES),
    ("GET", "/guest-bookings", R, BOTH, "Rides arranged for someone else (sent) and for you (received)", None, ref("GuestBookings")),
    ("POST", "/guest-bookings", R, BOTH, "Arrange a ride for another adult with their own rider account. Nothing is requested from drivers until they accept",
     obj({"request_id": KEY, "traveler": S,
          "itinerary": obj({"pickup_at": TIME, "return_at": nullable(TIME), "vehicle": VEHICLE, "seats": {"type": "integer", "minimum": 1},
                            "bags": {"type": "integer", "minimum": 0}, "origin": POINT, "destination": POINT},
                           {"experience": ref("Experience"), "price_mode": enum("OFFERS", "BOOK_NOW"), "comfort": ref("Comfort"),
                            "pickup_note": nullable(S)}, extra=False)}, extra=False), ref("GuestBooking")),
    ("POST", "/guest-bookings/{id}/answer", R, BOTH, "The traveler accepts (the ride becomes theirs) or declines",
     obj({"request_id": KEY, "expected_version": INT, "accept": BOOL},
         {"share_updates": BOOL, "pay_with": PAY_WITH,
          "trip_profile": obj({"profile": enum("PERSONAL", "BUSINESS"), "purpose": nullable(S)}, extra=False)}, extra=False), ref("GuestBooking")),
    ("POST", "/guest-bookings/{id}/revoke", R, BOTH, "The booker withdraws it before it's accepted",
     obj({"request_id": KEY, "expected_version": INT}, extra=False), ref("GuestBooking")),
    ("POST", "/guest-bookings/{id}/sharing", R, BOTH, "The traveler starts or stops sharing trip updates with the booker",
     obj({"request_id": KEY, "expected_version": INT, "share_updates": BOOL}, extra=False), ref("GuestBooking")),
    ("GET", "/requests/{id}/offers", R, BOTH, "Private driver offers for one ride", None, array(ref("Offer"))),
    ("POST", "/requests/{id}/accept", R, BOTH, "Accept an offer (demo; signed-in mode pays through checkout first)",
     obj({"offer_id": UUID}), RIDE),
    ("POST", "/requests/{id}/checkout", R, PILOT, "Pay with the synthetic test card and accept the offer",
     obj({"request_id": KEY, "offer_id": UUID, "scenario": enum("APPROVE_TEST")}), ANY),
    ("POST", "/requests/{id}/repeat", R, PILOT, "Ride again: the same completed trip, car and comfort at a new pickup time; drivers send fresh offers",
     obj({"request_id": KEY, "pickup_at": S}, extra=False), RIDE),
    ("POST", "/requests/{id}/search-again", R, BOTH, "Ask drivers again now when no one has offered yet",
     obj({"request_id": KEY, "expected_version": VERSION}), ANY),
    ("POST", "/requests/{id}/dropoff-change", R, BOTH, "Change the drop-off on a city ride: preview:true shows the new price and changes nothing; otherwise sends it to the driver",
     obj({"request_id": KEY, "expected_version": INT, "destination": POINT}, {"preview": BOOL}, extra=False),
     obj({"id": UUID, "status": S, "version": INT, "dropoff_change": ref("DropoffChange")})),
    ("POST", "/requests/{id}/dropoff-change/withdraw", R, BOTH, "Withdraw a drop-off change the driver hasn't answered",
     obj({"request_id": KEY, "expected_version": INT}, extra=False), obj({"id": UUID, "status": S, "version": INT, "dropoff_change": ref("DropoffChange")})),
    ("POST", "/requests/{id}/dropoff-change/answer", D, BOTH, "Accept (route and price change) or decline (the original ride stays) the rider's new drop-off",
     obj({"request_id": KEY, "expected_version": INT, "accept": BOOL}, extra=False), obj({"id": UUID, "status": S, "version": INT, "dropoff_change": ref("DropoffChange")})),
    ("GET", "/ride-extras", RD, BOTH, "Waiting and toll rules: free minutes, per-minute rate, cap; tolls need the rider's approval", None,
     obj({"free_wait_min": INT, "wait_cents_per_min": INT, "wait_max_charged_min": INT, "airport_pickup_waiting": S,
          "toll_max_cents": INT, "toll_estimate": S, "tolls_need_rider_approval": BOOL, "passed_to_driver": S, "policy_version": S, "synthetic": BOOL})),
    ("POST", "/requests/{id}/tolls", D, BOTH, "Report the tolls actually paid on this ride (during the ride); the rider approves",
     obj({"request_id": KEY, "expected_version": INT, "amount_cents": INT}, extra=False), obj({"id": UUID, "status": S, "version": INT, "extras": ref("RideExtras")})),
    ("POST", "/requests/{id}/tolls/answer", R, BOTH, "Approve or decline the tolls your driver reported. Only approved tolls are charged",
     obj({"request_id": KEY, "expected_version": INT, "accept": BOOL}, extra=False), obj({"id": UUID, "status": S, "version": INT, "extras": ref("RideExtras")})),
    ("GET", "/blocked-drivers", R, BOTH, "Drivers you blocked: never matched with you again", None,
     obj({"drivers": array(ref("DriverBlock")), "max": INT})),
    ("POST", "/requests/{id}/block-driver", R, BOTH, "Block the driver of a past ride (completed, or cancelled after assignment). The driver isn't told",
     obj({"request_id": KEY}, extra=False), ref("DriverBlock")),
    ("POST", "/blocked-drivers/{id}/unblock", R, BOTH, "Unblock a driver", obj({"request_id": KEY}, extra=False), obj({"unblocked": UUID})),
    ("GET", "/emergency-contacts", RD, BOTH, "Your emergency contacts (up to 3; numbers shown as a hint)", None,
     obj({"contacts": array(ref("EmergencyContact")), "max": INT, "synthetic": BOOL})),
    ("POST", "/emergency-contacts", RD, BOTH, "Save an emergency contact: a name and a fictional 555-0100..0199 test number",
     obj({"request_id": KEY, "name": S, "number": S}, extra=False), ref("EmergencyContact")),
    ("POST", "/emergency-contacts/{id}/delete", RD, BOTH, "Remove an emergency contact; they get no later alerts",
     obj({"request_id": KEY}, extra=False), obj({"removed": UUID})),
    ("POST", "/requests/{id}/sos", RD, BOTH, "SOS on a live ride: opens an alert and sends your contacts a trip link (simulated). Call 911 if in danger",
     obj({"request_id": KEY}, extra=False), ref("SosAlert")),
    ("GET", "/my-cases", RD, BOTH, "Your safety reports, SOS alerts and help requests: reference, status, next step, messages", None, array(ref("MyCase"))),
    ("POST", "/my-cases/{id}/reply", RD, BOTH, "Answer RideGuru on one of your cases (fixed replies only)",
     obj({"request_id": KEY, "kind": enum("safety", "sos", "support"), "reply": enum("STILL_NEED_HELP", "NO_LONGER_NEEDED")}, extra=False), ref("MyCase")),
    ("GET", "/sos", RD, BOTH, "Your SOS alerts", None, array(ref("SosAlert"))),
    ("POST", "/sos/{id}/safe", RD, BOTH, "I'm safe: closes the alert and tells your contacts (simulated)",
     obj({"request_id": KEY}, extra=False), ref("SosAlert")),
    ("POST", "/requests/{id}/pickup-note", R, BOTH, "Note for the driver at pickup (null clears); until the ride starts, seen only by the assigned driver",
     obj({"request_id": S, "note": nullable(S)}, extra=False), obj({"ride_id": UUID, "pickup_note": nullable(ref("PickupNote"))})),
    ("GET", "/saved-places", R, BOTH, "Home, Work and other places saved on the account (private to the rider)", None, ref("SavedPlaces")),
    ("POST", "/saved-places", R, BOTH, "Save a place (one Home, one Work, up to 20), with an optional note for the driver",
     obj({"request_id": S, "kind": enum("HOME", "WORK", "OTHER"), "name": S, "point": obj({"lat": {"type": "number"}, "lon": {"type": "number"}}, {"label": S})},
         {"pickup_note": nullable(S)}, extra=False), ref("SavedPlace")),
    ("POST", "/saved-places/{id}/update", R, BOTH, "Rename a place, change its kind, point or note",
     obj({"request_id": S, "expected_version": INT}, {"kind": enum("HOME", "WORK", "OTHER"), "name": S,
         "point": obj({"lat": {"type": "number"}, "lon": {"type": "number"}}, {"label": S}), "pickup_note": nullable(S)}, extra=False), ref("SavedPlace")),
    ("POST", "/saved-places/{id}/delete", R, BOTH, "Delete a saved place", obj({"request_id": S}, extra=False), ref("SavedPlaces")),
    ("GET", "/travel-profiles", R, BOTH, "Personal and Business profiles, and reward points", None, ref("TravelProfiles")),
    ("POST", "/travel-profiles/business", R, BOTH, "Add or change the business profile",
     obj({"request_id": KEY, "company": S, "expense_code": nullable(S), "pay_with": enum("BUSINESS_CARD", "COMPANY_BILLING"),
          "default": enum("PERSONAL", "BUSINESS")}), ref("TravelProfiles")),
    ("POST", "/travel-profiles/business/remove", R, BOTH, "Remove the business profile", obj({"request_id": KEY}), ref("TravelProfiles")),
    ("GET", "/travel-profiles/statement/{id}", R, BOTH, "Business rides for a period, for an expense report", None, ref("BusinessStatement")),
    ("POST", "/requests/{id}/trip-profile", R, BOTH, "Tag a ride Personal or Business",
     obj({"request_id": KEY, "profile": enum("PERSONAL", "BUSINESS"), "purpose": nullable(S)}), ANY),
    ("POST", "/requests/{id}/rider-ready", R, BOTH, "Tell your driver you're coming out, or at the car (after they arrive)",
     obj({"request_id": KEY, "state": enum("COMING_OUT", "AT_CAR")}), ANY),
    ("POST", "/requests/{id}/cancel", R, BOTH, "Cancel a ride", obj({"request_id": KEY, "expected_version": VERSION}), RIDE),
    ("POST", "/requests/{id}/tip", R, BOTH, "Tip your driver: change or remove it (0) during the ride, or add one within 24 hours after. The driver gets all of it",
     obj({"request_id": KEY, "expected_version": VERSION, "amount_cents": {"type": "integer", "minimum": 0, "maximum": 20000}}, extra=False), ref("TipReceipt")),
    # Shared rides (quick demo; signed-in mode refuses opting in until per-rider payment holds exist)
    # Flight tracking for airport pickups (quick demo; test flights are airline RG)
    ("POST", "/flights/lookup", R, BOTH, "Look up a flight: scheduled and expected arrival, terminal, and the pickup it suggests",
     obj({"airline": S, "number": S, "date": S, "airport": enum("IAH", "HOU"), "international": BOOL}, extra=False), ref("FlightLookup")),
    ("POST", "/requests/{id}/flight-change", R, BOTH, "Give the new flight after a cancellation or rebooking",
     obj({"request_id": KEY, "expected_version": VERSION, "flight": FLIGHT_IN}, extra=False), ANY),
    # Driver verification (quick demo): license, citizenship or work authorization, expiry
    ("GET", "/verification", D, BOTH, "Your verification: documents, checks, what's still needed, reminders", None, ref("Verification")),
    ("POST", "/verification/work-status", D, BOTH, "U.S. citizen, permanent resident, or work permit",
     obj({"request_id": KEY, "work_status": WORK_STATUS}, extra=False), ref("Verification")),
    ("POST", "/verification/scan", D, BOTH, "Send a scan from the app's camera (test mode: a SAMPLE scan with a test scenario)",
     obj({"request_id": KEY, "document": DOC_KIND,
          "scenario": enum("CLEAN", "BARCODE_MISMATCH", "RECORDS_NO_MATCH", "FACE_NO_MATCH", "BACKGROUND_RECORD", "UNREADABLE"),
          "expires_on": nullable(S)}, extra=False), ref("Verification")),
    ("POST", "/verification/dispute", D, BOTH, "Answer a notice about your background check", obj({"request_id": KEY, "message": S}, extra=False), ref("Verification")),
    # Driver cars (quick demo): add, classify, review, switch, keep registered and clean
    ("GET", "/vehicle-rules", D, BOTH, "What a car needs: age, seats, classes, tiers, and the yearly upkeep", None, ref("VehicleRules")),
    ("GET", "/vehicles", D, BOTH, "Your cars: status, classes, what's due, holds", None, array(ref("Vehicle"))),
    ("GET", "/vehicles/vin/{id}", D, BOTH, "Look up a car by its VIN: make, model, year, body, doors, seats and fuel, filled in for the driver",
     None, ref("VinLookup")),
    ("POST", "/vehicles/preview", D, BOTH, "Check a car before adding it: VIN, classes it fits, what keeps it out",
     obj({}, CAR_IN), ref("CarClasses")),
    ("POST", "/vehicles", D, BOTH, "Add a car for review (test mode: SAMPLE VIN and test photos)",
     obj({"request_id": KEY, **CAR_IN}, CAR_DOCS, extra=False), ref("Vehicle")),
    ("POST", "/vehicles/{id}/activate", D, BOTH, "Drive this approved car from now on",
     obj({"request_id": KEY, "expected_version": VERSION}, extra=False), ref("Vehicle")),
    ("POST", "/vehicles/{id}/update", D, BOTH, "Send new documents, the yearly review, a clean-car fix or changed details",
     obj({"request_id": KEY, "expected_version": VERSION, "kind": enum("DOCUMENTS", "ANNUAL_REVIEW", "HOLD_FIX", "RESUBMIT")},
         {**CAR_DOCS, "car": obj({}, CAR_IN)}, extra=False), ref("Vehicle")),
    ("POST", "/vehicles/{id}/retire", D, BOTH, "Remove a car you no longer drive",
     obj({"request_id": KEY, "expected_version": VERSION}, extra=False), ref("Vehicle")),
    ("POST", "/requests/{id}/car-report", R, BOTH, "Tell the co-op the car wasn't clean, smelled, was damaged or wasn't the listed car",
     obj({"request_id": KEY, "issue": enum("NOT_CLEAN", "ODOR", "SMOKE", "DAMAGE", "DIFFERENT_CAR")}, extra=False),
     obj({"recorded": BOOL, "hold": nullable(S)})),
    # Driver businesses: own customers, bookings and calendar (quick demo)
    ("GET", "/business", D, BOTH, "Your business: settings, booking rules and invite code", None, ref("Business")),
    ("POST", "/business", D, BOTH, "Turn on or change your business and booking rules",
     obj({"request_id": KEY, "name": S, "booking_days": INT, "notice_minutes": INT, "buffer_minutes": INT,
          "max_rides_per_day": INT, "marketplace": MARKETPLACE, "workdays": array(INT), "start": S, "end": S,
          "expected_version": INT}, extra=False), ref("Business")),
    ("GET", "/business/customers", D, BOTH, "Your customers", None, array(ref("Customer"))),
    ("POST", "/business/customers/search", D, BOTH, "One page of your customers, searched by rider, note or tag (read only)",
     obj({"query": S, "after": nullable(S), "limit": {"type": "integer", "minimum": 1, "maximum": 50}}, extra=False), ref("CustomerPage")),
    ("POST", "/business/invite-code/rotate", D, BOTH, "Replace your invite code; the old one stops working (signed-in pilot)",
     obj({"request_id": KEY}, extra=False), obj({"invite_code": S})),
    ("POST", "/business/customers/{id}/note", D, BOTH, "Your private note and tags for a customer",
     obj({"request_id": KEY, "note": S, "tags": array(S), "expected_version": INT}, extra=False), ref("Customer")),
    ("GET", "/business/calendar", D, BOTH, "The next 7 days: rides, requests for you, rides waiting for a rider's OK, blocked time", None, ref("Calendar")),
    ("POST", "/business/blocks", D, BOTH, "Block time on your calendar",
     obj({"request_id": KEY, "start": TIME, "end": TIME, "note": S}, extra=False), ref("Block")),
    ("POST", "/business/blocks/{id}/remove", D, BOTH, "Remove a block", obj({"request_id": KEY}, extra=False), ANY),
    ("GET", "/business/rides", D, BOTH, "Rides you entered for customers", None, array(ref("RideProposal"))),
    ("POST", "/business/rides", D, BOTH, "Enter a ride for one of your customers; they confirm it",
     obj({"request_id": KEY, "rider_id": S, "origin_id": S, "destination_id": S, "pickup_at": TIME,
          "vehicle": VEHICLE, "seats": INT, "bags": INT, "fare_cents": nullable(CENTS)}, extra=False), ref("RideProposal")),
    ("POST", "/business/rides/{id}/withdraw", D, BOTH, "Withdraw a ride the rider hasn't confirmed", obj({"request_id": KEY}, extra=False), ref("RideProposal")),
    ("GET", "/my-drivers", R, BOTH, "Drivers you book directly", None, array(ref("MyDriver"))),
    ("POST", "/my-drivers", R, BOTH, "Add a driver with their code; signed-in pilot needs consent: true",
     obj({"request_id": KEY, "code": S}, {"consent": BOOL}, extra=False), array(ref("MyDriver"))),
    ("POST", "/my-drivers/{id}/leave", R, BOTH, "Stop being this driver's customer", obj({"request_id": KEY}, extra=False), array(ref("MyDriver"))),
    ("GET", "/ride-proposals", R, BOTH, "Rides your drivers entered for you", None, array(ref("RideProposal"))),
    ("POST", "/ride-proposals/{id}/confirm", R, BOTH, "Confirm a ride your driver entered", obj({"request_id": KEY}, extra=False), ref("RideProposal")),
    ("POST", "/ride-proposals/{id}/decline", R, BOTH, "Decline a ride your driver entered", obj({"request_id": KEY}, extra=False), ref("RideProposal")),
    # How a ride is paid: in the app (5% fee) or straight to the driver (PAY-01)
    ("GET", "/payment-settings", D, BOTH, "How you get paid: in the app, directly, or either", None, ref("PaymentSettings")),
    ("POST", "/payment-settings", D, BOTH, "Change how you get paid",
     obj({"request_id": KEY, "collect": PAY_WITH, "direct_methods": array(DIRECT_METHOD), "expected_version": INT}, extra=False),
     ref("PaymentSettings")),
    ("GET", "/driver/today", D, BOTH, "Your day: paid earnings so far, rides done and booked, next pickup with a leave-by time when it can be worked out, and the next 24 hours",
     None, ref("DriverToday")),
    ("GET", "/driver/statement/{id}", D, BOTH, "Earnings statement for week, month, quarter, year or last-year: fares, tips, fees, dues, miles, and one row per trip",
     None, ref("DriverStatement")),
    ("GET", "/collections", D, BOTH, "Your money by payment type, and what you owe the co-op from direct-pay rides", None, ref("Collections")),
    ("POST", "/requests/{id}/collected", D, BOTH, "Record that the rider paid you directly, at pickup or drop-off",
     obj({"request_id": KEY, "method": DIRECT_METHOD, "moment": enum("PICKUP", "DROPOFF")}, extra=False), ref("Ride")),
    ("POST", "/requests/{id}/request-payment", D, BOTH, "Ask the rider to pay in the app", obj({"request_id": KEY}, extra=False), ref("Ride")),
    ("POST", "/requests/{id}/pay", R, BOTH, "Pay for your ride in the app (simulated)", obj({"request_id": KEY}, extra=False), ref("Ride")),
    ("POST", "/requests/{id}/share-ride", R, BOTH, "Share this ride: 0 (nonstop), 1 or 2 stops, and what happens with no match",
     obj({"request_id": KEY, "max_stops": {"type": "integer", "enum": [0, 1, 2]}, "if_no_match": enum("RIDE_ALONE", "CANCEL")}, extra=False), RIDE),
    ("POST", "/requests/{id}/share-answer", R, BOTH, "Say yes or no to a proposed shared trip",
     obj({"request_id": KEY, "group_id": UUID, "accept": BOOL}, extra=False), RIDE),
    # Flash discounts on empty trips home from the airport (MATCH-05)
    ("GET", "/empty-legs", RD, BOTH, "Flash discounts: drivers heading home empty from an airport", None, array(ref("FlashListing"))),
    ("POST", "/empty-legs", D, BOTH, "List your empty trip home at a discount, right after an airport drop-off",
     obj({"request_id": KEY, "anchor_id": UUID, "zone": S, "discount_percent": {"type": "integer", "enum": [10, 20, 30]},
          "wait_min": {"type": "integer", "enum": [30, 45, 60]}, "at_airport": {"const": True}}, extra=False), ref("MyFlashListing")),
    ("GET", "/empty-legs/mine", D, BOTH, "Your recent flash listings", None, array(ref("MyFlashListing"))),
    ("POST", "/empty-legs/{id}/end", D, BOTH, "End your flash listing", obj({"request_id": KEY}, extra=False), ref("MyFlashListing")),
    ("GET", "/shared-trips", D, BOTH, "Shared trips this driver can take (fixed price)", None, array(ref("SharedTrip"))),
    ("POST", "/shared-trips/{id}/take", D, BOTH, "Take a shared trip: every ride in it is assigned to you",
     obj({"request_id": KEY}, extra=False), ANY),
    ("GET", "/requests/{id}/share", R, BOTH, "Whether a family trip link is active", None, ref("TripLinkStatus")),
    ("POST", "/requests/{id}/share", R, BOTH, "Create a trip link for family (replaces any earlier link)",
     obj({"request_id": KEY}, extra=False), ref("TripLink")),
    ("POST", "/requests/{id}/share-stop", R, BOTH, "Stop the trip link", obj({"request_id": KEY}, extra=False), ANY),
    ("POST", "/requests/{id}/pickup", R, BOTH, "Move the pickup time (an assigned driver must confirm it)",
     obj({"request_id": KEY, "expected_version": VERSION, "observed_at": TIME, "ready_at": TIME}), RIDE),
    ("POST", "/requests/{id}/issue-pin", R, BOTH, "Confirm the car matches and show the 6-digit start PIN",
     obj({"request_id": KEY, "expected_version": VERSION, "identity_matched": {"const": True}}), ANY),

    # Rider: flights (signed-in mode)
    ("GET", "/flight-plans", R, PILOT, "Flights linked to the rider's airport rides", None, array(ref("FlightPlan"))),
    ("POST", "/requests/{id}/flight-plan", R, PILOT, "Link a test flight to an airport ride",
     obj({"request_id": KEY, "expected_version": VERSION, "flight_ref": S, "scheduled_at": TIME,
          "buffer_minutes": {"type": "integer", "minimum": 15, "maximum": 240}}), ANY),
    ("POST", "/requests/{id}/flight-decision", R, PILOT, "Keep the pickup, move it later, or unlink the flight",
     obj({"request_id": KEY, "expected_version": VERSION,
          "decision": enum("KEEP_PICKUP", "APPLY_LATER_PICKUP", "UNLINK")}), ANY),

    # Shared: after the ride, help and safety
    ("GET", "/feedback", RD, BOTH, "Ratings already given", None, array(ref("Feedback"))),
    ("POST", "/requests/{id}/feedback", RD, BOTH, "Rate a completed ride",
     obj({"request_id": KEY, "rating": {"type": "integer", "minimum": 1, "maximum": 5}, "tags": array(S)}), ANY),
    ("POST", "/requests/{id}/support", RD, PILOT, "Open a support case for a ride",
     obj({"request_id": KEY, "kind": S}, {"item_category": nullable(S), "share_with_counterpart": BOOL}), ANY),
    ("POST", "/support-cases/{id}/withdraw", RD, PILOT, "Withdraw your open help request",
     obj({"request_id": KEY, "expected_version": INT}, extra=False), ANY),
    ("POST", "/support-cases/{id}/reopen", RD, PILOT, "Reopen your help request: once after it is resolved, or once after withdrawing",
     obj({"request_id": KEY, "expected_version": INT}, extra=False), ANY),
    ("POST", "/requests/{id}/safety-report", RD, BOTH, "Report a safety concern",
     obj({"request_id": KEY, "category": S}), ANY),

    # Shared: masked contact during a trip (sandbox: no SMS or calls are placed)
    ("GET", "/requests/{id}/messages", RD, BOTH, "Messages and test calls between the rider and driver of a trip", None, ref("TripMessages")),
    ("POST", "/requests/{id}/messages", RD, BOTH, "Send a short message (numbers and emails are hidden)",
     obj({"request_id": KEY, "text": S}, extra=False), ref("TripMessages")),
    ("POST", "/requests/{id}/call", RD, BOTH, "Get a masked test number to call the other person (sandbox)",
     obj({"request_id": KEY}, extra=False), ref("MaskedCall")),

    # Shared: consented location during a trip (signed-in mode). Riders share single
    # points; drivers can opt in to live updates while the app is open.
    ("GET", "/requests/{id}/location", RD, PILOT, "The other person's latest shared point, if any", None, ref("LocationView")),
    ("POST", "/requests/{id}/location-snapshot", RD, PILOT, "Share one point for up to 30 seconds",
     obj({"expected_version": VERSION, "share": {"const": True}, "lat": {"type": "number"}, "lon": {"type": "number"},
          "accuracy_m": {"type": "number"}, "observed_at": TIME, "source": S}), ANY),
    ("POST", "/requests/{id}/location-consent", RD, PILOT, "Opt in to live sharing (true) or stop sharing (false)",
     obj({"share": BOOL}), ANY),
    ("POST", "/requests/{id}/location", RD, PILOT, "Send a live position after opting in (at most once a second)",
     obj({"lat": {"type": "number"}, "lon": {"type": "number"}, "accuracy_m": {"type": "number"},
          "observed_at": TIME, "source": enum("SIMULATOR", "DEVICE_TEST")}), ANY),

    # Driver: going online, invitations and offers
    ("GET", "/availability", D, BOTH, "Whether the driver is taking rides", None, ref("Availability")),
    ("POST", "/availability", D, BOTH, "Go online or offline",
     obj({"request_id": KEY, "expected_version": VERSION, "available": BOOL}, {"until": nullable(TIME)}),
     ref("Availability")),
    ("GET", "/invitations", D, BOTH, "Rides the driver may offer on", None, array(ref("Invitation"))),
    ("POST", "/invitations/{id}/bid", D, BOTH, "Send a private fare offer",
     obj({"request_id": KEY, "driver_fare_cents": CENTS}), ref("Offer")),
    ("POST", "/invitations/{id}/withdraw", D, BOTH, "Take back your open offer before the rider accepts",
     obj({"request_id": KEY}, extra=False), ref("Offer")),
    ("POST", "/invitations/{id}/replacement", D, BOTH, "Take over a released ride at the posted fare",
     obj({"request_id": KEY, "expected_version": VERSION, "driver_fare_cents": CENTS}), ANY),

    # Driver: the trip
    ("GET", "/assignments", D, BOTH, "The driver's accepted rides (with connection guidance)", None, RIDES),
    ("POST", "/requests/{id}/ack-pickup", D, BOTH, "Confirm a rider's changed pickup time",
     obj({"request_id": KEY, "expected_version": VERSION}), RIDE),
    ("POST", "/requests/{id}/driver-stage", D, BOTH, "On the way / arrived",
     obj({"request_id": KEY, "expected_version": VERSION, "stage": S}), RIDE),
    ("POST", "/requests/{id}/start", D, BOTH, "Start the trip with the rider's PIN",
     obj({"request_id": KEY, "expected_version": VERSION, "pin": {"type": "string", "pattern": "^[0-9]{6}$"}}), RIDE),
    ("POST", "/requests/{id}/delay", D, BOTH, "Report a later finish for the current trip",
     obj({"request_id": KEY, "expected_version": VERSION, "observed_at": TIME, "estimated_end_at": TIME}), RIDE),
    ("POST", "/requests/{id}/complete", D, BOTH, "Finish the trip", obj({"request_id": KEY, "expected_version": VERSION}), RIDE),
    ("POST", "/requests/{id}/release", D, BOTH, "Hand a ride back so another driver can take it",
     obj({"request_id": KEY, "expected_version": VERSION, "reason": S}, {"only_if_conflict": BOOL}), ANY),
    ("GET", "/trip-history", D, BOTH, "Completed rides", None, RIDES),

    # Driver: a ride back from the airport
    ("GET", "/return-anchors", D, BOTH, "Drop-offs the driver could find a ride back from", None, array(ref("ReturnAnchor"))),
    ("POST", "/return-plan", D, BOTH, "Rank ride-back options for one drop-off",
     obj({"anchor_id": UUID, "destination": S, "deadline": TIME, "max_wait_min": INT,
          "vehicle_cost_cents_per_mile": CENTS, "time_value_cents_per_hour": CENTS,
          "min_incremental_value_cents": CENTS},
         {"hypothetical_driver_fare_cents": CENTS, "at_airport_if_completed": BOOL}), ANY),
    ("GET", "/return-watch", D, PILOT, "The driver's saved ride-back watch", None, ANY),
    ("POST", "/return-watch", D, PILOT, "Start or stop watching for a ride back",
     obj({"request_id": KEY, "expected_version": VERSION, "enabled": BOOL, "plan": nullable(ANY)}), ANY),
    ("POST", "/invitations/{id}/return-offer", D, PILOT, "Offer on a ride the watch found",
     obj({"request_id": KEY, "expected_version": VERSION}), ANY),

    # Driver: onboarding and money (signed-in mode)
    ("GET", "/subscription", D, BOTH, "The driver's subscription: per-trip fee capped daily, first 30 days free", None, ref("Subscription")),
    ("GET", "/onboarding", D, PILOT, "The driver's application", None, ANY),
    ("POST", "/onboarding", D, PILOT, "Submit test documents and vehicle details",
     obj({"request_id": KEY, "fixture": enum("VALID_TEST_DOCUMENTS"), "vehicle": VEHICLE,
          "child_seats": {"type": "integer", "minimum": 0}, "wheelchair_accessible": BOOL}), ANY),
    ("GET", "/wallet", D, PILOT, "Synthetic earnings and payouts", None, ANY),
    ("POST", "/account/delete", RD, PILOT, "Delete my account (type DELETE). Refused while a ride is booked or under way, or money is owed; sessions end and sign-in stops working",
     obj({"request_id": KEY, "confirm": S}, extra=False), obj({"deleted": BOOL, "deleted_at": TIME})),
]


def operation_id(method, path):
    words = [w for w in path.replace("{id}", "by-id").strip("/").replace("-", "/").split("/") if w]
    return method.lower() + "".join(w.capitalize() for w in words)


# Writes that answer 201 Created the first time (a retry with the same key may answer 200).
CREATED = {("POST", "/guest-bookings"), ("POST", "/emergency-contacts"), ("POST", "/requests/{id}/sos"), ("POST", "/saved-places"), ("POST", "/auth/register"), ("POST", "/auth/phone/start"), ("POST", "/itineraries"), ("POST", "/invitations/{id}/bid"), ("POST", "/invitations/{id}/return-offer"), ("POST", "/requests/{id}/safety-report"), ("POST", "/requests/{id}/feedback"), ("POST", "/requests/{id}/support"), ("POST", "/requests/{id}/messages"), ("POST", "/requests/{id}/share"), ("POST", "/onboarding"), ("POST", "/auth/provider/start"), ("POST", "/auth/provider/exchange")}
PUBLIC = {("GET", "/geo/api/"), ("GET", "/geo/reverse"), ("POST", "/auth/register"), ("POST", "/auth/login"), ("POST", "/auth/phone/start"), ("POST", "/auth/phone/verify"), ("GET", "/auth/providers"), ("POST", "/auth/provider/start"), ("POST", "/auth/provider/synthetic"), ("POST", "/auth/provider/exchange")}

# Path ids that aren't UUIDs.
PATH_ID = {("GET", "/driver/statement/{id}"): enum(*STATEMENT_PERIODS), ("GET", "/travel-profiles/statement/{id}"): enum(*STATEMENT_PERIODS)}

# Query parameters (in: query) by operation.
QUERY = {
    ("GET", "/geo/api/"): [("q", {"type": "string", "minLength": 3, "maxLength": 120})],
    ("GET", "/geo/reverse"): [("lat", {"type": "number", "minimum": -90, "maximum": 90}),
                              ("lon", {"type": "number", "minimum": -180, "maximum": 180})],
}


def build():
    paths = {}
    for method, path, roles, modes, summary, body, response in OPS:
        ok = "201" if (method, path) in CREATED else "200"
        op = {
            "operationId": operation_id(method, path),
            "summary": summary,
            "x-roles": list(roles),
            "x-modes": list(modes),
            "security": [] if (method, path) in PUBLIC else
                        ([{"demoActor": []}, {"bearer": []}] if "demo" in modes else [{"bearer": []}]),
        }
        if "{id}" in path:
            op["parameters"] = [{"name": "id", "in": "path", "required": True, "schema": PATH_ID.get((method, path), UUID)}]
        for name, schema in QUERY.get((method, path), []):
            op.setdefault("parameters", []).append({"name": name, "in": "query", "required": True, "schema": schema})
        if body is not None:
            op["requestBody"] = {"required": True, "content": {"application/json": {"schema": body}}}
        op["responses"] = {
            ok: {"description": "OK", "content": {"application/json": {"schema": response}}},
            "default": {"description": "Error", "content": {"application/json": {"schema": ref("Error")}}},
        }
        paths.setdefault(path, {})[method.lower()] = op
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "RideGuru app API",
            "version": "0.1.0",
            "description": (
                "The calls the RideGuru rider and driver apps make. Synthetic test data only. "
                "Generated by scripts/build_app_openapi.py; edit that file, not this one. "
                "x-roles says who calls an operation; x-modes says which local server serves it "
                "(demo = community_local.py, pilot = pilot_local.py). Writes that carry request_id are "
                "safe to retry with the same key."
            ),
            "license": {"name": "AGPL-3.0-only", "identifier": "AGPL-3.0-only"},
        },
        "servers": [{"url": "http://127.0.0.1:8081", "description": "Demo (community_local.py)"},
                    {"url": "http://127.0.0.1:8082", "description": "Signed in (pilot_local.py)"}],
        "paths": dict(sorted(paths.items())),
        "components": {
            "schemas": COMPONENTS,
            "securitySchemes": {
                "bearer": {"type": "http", "scheme": "bearer", "description": "Token from POST /auth/login (signed-in mode)."},
                "demoActor": {"type": "apiKey", "in": "header", "name": "X-Demo-Actor",
                              "description": "Demo identity: rider-a, rider-b, driver-a or driver-b (demo mode only)."},
            },
        },
    }


def render():
    return json.dumps(build(), indent=2) + "\n"


def main():
    text = render()
    if "--check" in sys.argv:
        if not OUT.exists() or OUT.read_text() != text:
            print(f"{OUT.relative_to(ROOT)} is out of date. Run: python scripts/build_app_openapi.py")
            return 1
        print("Contract is up to date.")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text)
    print(f"Wrote {OUT.relative_to(ROOT)} ({len(OPS)} operations)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
