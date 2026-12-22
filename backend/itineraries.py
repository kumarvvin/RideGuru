# SPDX-License-Identifier: AGPL-3.0-only
"""Atomic creation of one or two requests, with an immutable place catalog."""
from copy import copy
from datetime import timedelta
from hashlib import sha256
import json
import re
from uuid import uuid4

from .app import Problem, dt
from . import comfort, places_geo
from .local_routing import POINTS
from .pricing import ROUTES

# IDs are immutable and versioned. No personal addresses or provider calls.
def catalog():
    for area, (lat, lon) in POINTS.items():
        names = {"IAH": ("Bush Intercontinental · Terminal A", "Bush Intercontinental · Terminal C"),
                 "HOU": ("Hobby · Arrivals", "Hobby · Departures")}.get(
                     area, ("100 Demo Plaza", "200 Sample Boulevard"))
        for i, label in enumerate(names):
            yield {"id": "v1-"+area.lower().replace(" ", "-")+"-"+str(i),
                   "area": area, "label": label, "lat": round(lat+.003*i,6),
                   "lon": round(lon+.003*i,6)}


PLACES = {p["id"]:p for p in catalog()}


def corridor(origin, destination):
    a, b = origin["area"], destination["area"]
    if a == b or (a in ROUTES and b in ROUTES):
        raise Problem(400, "Choose different areas and at most one airport")
    if a in ROUTES or b in ROUTES:
        airport, zone = (a,b) if a in ROUTES else (b,a)
        return dict(airport=airport, zone=zone,
                    direction="FROM_AIRPORT" if a == airport else "TO_AIRPORT")
    return dict(airport=None, zone=a, destination_zone=b, direction="CITY")


def submit(market, rider, command):
    base = {"request_id","pickup_at","return_at","vehicle","seats","bags"}
    by_id, by_point = base|{"origin_id","destination_id"}, base|{"origin","destination"}
    keys = set(command) - {"experience","price_mode","pay_with","driver_id","driver_policy","flight","comfort","trip_profile","pickup_note"} if isinstance(command,dict) else None
    if keys not in (by_id, by_point):
        raise Problem(400,"Invalid itinerary fields")
    mode = command.get("price_mode","OFFERS")
    if mode not in ("OFFERS","BOOK_NOW"):
        raise Problem(400,"price_mode must be OFFERS or BOOK_NOW")
    pay_with = command.get("pay_with")
    if pay_with is not None:
        if pay_with not in ("IN_APP","DIRECT","EITHER"):
            raise Problem(400,"pay_with must be IN_APP, DIRECT or EITHER")
        if not getattr(market, "PAYMENT_CHOICE", True) and pay_with != "IN_APP":
            raise Problem(409,"Paying the driver directly is in the quick demo for now")
    if mode == "BOOK_NOW" and not getattr(market, "BOOK_NOW_ALLOWED", True):
        raise Problem(409,"Book now is in the quick demo for now; use Get offers")
    preferred = None
    if "driver_id" in command or "driver_policy" in command:
        if not getattr(market, "BUSINESS", False):
            raise Problem(409,"Booking a chosen driver is in the quick demo for now")
        preferred = market._preferred(rider, command.get("driver_id"), command.get("driver_policy"), command["pickup_at"])
    prefs = comfort.parse(command.get("comfort"))
    # #112: Personal or Business is part of the booking, checked before anything is created and
    # stored on every leg in the same step, so a booking is never left half-classified.
    profile = market._booking_profile(rider, command["trip_profile"]) if "trip_profile" in command else None
    # #91: a note for the driver goes with the first pickup; checked before anything is created.
    note = market._place_note(command["pickup_note"]) if command.get("pickup_note") is not None else None
    flight = command.get("flight")
    if flight is not None and not getattr(market, "FLIGHT_TRACKING", False):
        raise Problem(409,"In signed-in mode, link the flight from the ride after booking")
    key = command["request_id"]
    if not isinstance(key,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{8,80}",key):
        raise Problem(400,"Invalid itinerary key")
    try:
        digest = sha256(json.dumps(command,sort_keys=True,separators=(",",":"),
                                   allow_nan=False).encode()).hexdigest()
    except (TypeError,ValueError):
        raise Problem(400,"Invalid itinerary")
    prior = market._itineraries.get((rider,key))
    if prior:
        if prior["digest"] != digest:
            raise Problem(409,"This key already identifies another itinerary")
        return 200, {"id":prior["id"],"ride_ids":list(prior["rides"])}
    route = None
    if keys == by_point:
        # Any point (current location or a searched address), snapped to areas.
        a, b = places_geo.point(command["origin"],"pickup"), places_geo.point(command["destination"],"drop-off")
        trip = places_geo.corridor(a, b)
        miles10, minutes = places_geo.estimate(a, b)
        ia, ib = places_geo.anchors(trip)
        origin, dest = PLACES[ia], PLACES[ib]
        route = dict(pickup=a, dropoff=b, miles10=miles10, minutes=minutes)
    else:
        try:
            origin, dest = (PLACES[command[k]] for k in ("origin_id","destination_id"))
        except (KeyError,TypeError):
            raise Problem(400,"Select supported pickup and drop-off points")
    legs = [(origin,dest,command["pickup_at"],route)]
    if command["return_at"] is not None:
        back = route and dict(route, pickup=route["dropoff"], dropoff=route["pickup"])
        legs.append((dest,origin,command["return_at"],back))
    # create() appends only to these collections. Publish after every leg succeeds.
    # dispatch() holds the market lock. SQLite also holds its writer transaction.
    staged = copy(market)
    changed = ("_requests","_original_requests","_request_keys","_dispatch_state",
               "_invites","_events","_itineraries","_trip_points","_pickup_notes")
    for name in changed:
        setattr(staged,name,copy(getattr(market,name)))
    itinerary = str(uuid4())
    rides = []
    options = {k:command[k] for k in ("vehicle","seats","bags","experience") if k in command}
    for number,(start,end,stamp,leg_route) in enumerate(legs,1):
        if number==2 and dt(stamp) < earliest:
            raise Problem(400,"Return must follow the modeled arrival, including stops")
        trip = places_geo.corridor(leg_route["pickup"],leg_route["dropoff"]) if leg_route else corridor(start,end)
        payload = dict(options, **trip, pickup_at=stamp, request_id=str(uuid4()))
        # One flight per itinerary: it goes with the first leg at the airport.
        leg_flight = None
        if flight is not None and trip["direction"] != "CITY" and not any(staged._requests[x].get("flight") for x in rides):
            leg_flight = flight
        ride = staged.create(rider,payload,route=leg_route,price_mode=mode,pay_with=pay_with,preferred=preferred,flight=leg_flight,comfort=prefs)
        earliest = dt(stamp)+timedelta(minutes=ride["duration_min"])
        rid = ride["id"]
        if profile:
            staged._requests[rid]["trip_profile"] = dict(profile)
        if note and number == 1:
            staged._set_note(rid, note)
        rides.append(rid)
        staged._trip_points[rid] = dict(itinerary_id=itinerary,leg=number,
                                        origin_id=start["id"],destination_id=end["id"])
    if flight is not None and not any(staged._requests[x].get("flight") for x in rides):
        raise Problem(400,"A flight goes with an airport ride")
    staged._itineraries[rider,key] = dict(id=itinerary,digest=digest,rides=rides)
    staged._event("ITINERARY_CREATED",itinerary,rider)
    for name in changed:
        setattr(market,name,getattr(staged,name))
    return 201, {"id":itinerary,"ride_ids":list(rides)}


def private_view(market, ride):
    # Only for the owning rider or the currently assigned, active driver.
    result = market._request_view(ride)
    note = market.note_view(ride) if hasattr(market, "note_view") else None
    if note:
        result["pickup_note"] = note
    points = market._trip_points.get(ride["id"])
    if points:
        result["trip_points"] = dict(points)
    return result


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS trip_places(
        id TEXT PRIMARY KEY NOT NULL, area TEXT NOT NULL, label TEXT NOT NULL,
        lat REAL NOT NULL CHECK(lat BETWEEN -90 AND 90),
        lon REAL NOT NULL CHECK(lon BETWEEN -180 AND 180))""")
    for p in PLACES.values():
        db.execute("INSERT OR IGNORE INTO trip_places VALUES(:id,:area,:label,:lat,:lon)",p)
    verify_catalog(db)
    db.execute("""CREATE TABLE IF NOT EXISTS itineraries(
        id TEXT PRIMARY KEY NOT NULL, rider TEXT NOT NULL, command_key TEXT NOT NULL,
        digest TEXT NOT NULL CHECK(length(digest)=64),
        leg_count INTEGER NOT NULL CHECK(leg_count IN (1,2)), UNIQUE(rider,command_key))""")
    db.execute("""CREATE TABLE IF NOT EXISTS itinerary_legs(
        itinerary_id TEXT NOT NULL REFERENCES itineraries(id),
        leg INTEGER NOT NULL CHECK(leg IN (1,2)), ride_id TEXT UNIQUE NOT NULL,
        origin_id TEXT NOT NULL REFERENCES trip_places(id),
        destination_id TEXT NOT NULL REFERENCES trip_places(id),
        bucket TEXT NOT NULL DEFAULT '_requests' CHECK(bucket='_requests'),
        PRIMARY KEY(itinerary_id,leg), CHECK(origin_id<>destination_id),
        FOREIGN KEY(bucket,ride_id) REFERENCES entities(bucket,entity_key))""")


    db.execute("""CREATE TRIGGER IF NOT EXISTS check_leg BEFORE INSERT ON itinerary_legs
        BEGIN
          SELECT CASE WHEN NOT EXISTS (
            SELECT 1 FROM itineraries i JOIN entities e ON e.bucket='_requests'
              AND e.entity_key=NEW.ride_id AND e.owner=i.rider
            WHERE i.id=NEW.itinerary_id AND NEW.leg<=i.leg_count)
            THEN RAISE(ABORT,'Invalid leg owner or order') END;
          SELECT CASE WHEN NEW.leg=2 AND NOT EXISTS (
            SELECT 1 FROM itinerary_legs WHERE itinerary_id=NEW.itinerary_id AND leg=1
              AND destination_id=NEW.origin_id AND origin_id=NEW.destination_id)
            THEN RAISE(ABORT,'Invalid return route') END;
        END""")
    for name in ("trip_places","itineraries","itinerary_legs"):
        for verb in ("UPDATE","DELETE"):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS immutable_{name}_{verb}
                         BEFORE {verb} ON {name} BEGIN
                         SELECT RAISE(ABORT,'Immutable itinerary data'); END""")


def verify_catalog(db):
    stored = {r[0]:r[1:] for r in db.execute("SELECT id,area,label,lat,lon FROM trip_places")}
    if stored != {k:(p["area"],p["label"],p["lat"],p["lon"]) for k,p in PLACES.items()}:
        raise RuntimeError("Unexpected place catalog version")


def load(db,m):
    for iid,rider,key,digest,count in db.execute(
            "SELECT id,rider,command_key,digest,leg_count FROM itineraries"):
        m._itineraries[rider,key]=dict(id=iid,digest=digest,rides=[None]*count)
    indexed = {v["id"]:(owner,v) for (owner,_),v in m._itineraries.items()}
    for iid,n,rid,a,b in db.execute(
            "SELECT itinerary_id,leg,ride_id,origin_id,destination_id FROM itinerary_legs ORDER BY leg"):
        owner,row = indexed[iid]
        if rid not in m._requests:   # archived (finished long ago): keep the itinerary's record only
            row["rides"][n-1]=rid
            continue
        if n>len(row["rides"]) or m._requests[rid]["passenger"]!=owner:
            raise RuntimeError("Invalid itinerary ownership or sequence")
        ride = m._requests[rid]
        expected = (places_geo.corridor(ride["pickup_point"],ride["dropoff_point"]) if ride.get("pickup_point")
                    else corridor(PLACES[a],PLACES[b]))
        if any(ride.get(k)!=v for k,v in expected.items()):
            raise RuntimeError("Ride and itinerary disagree")
        if n==2 and row["rides"][0] in m._requests:
            first=m._trip_points.get(row["rides"][0])
            if not first or (a,b)!=(first["destination_id"],first["origin_id"]):
                raise RuntimeError("Invalid return route")
        row["rides"][n-1]=rid
        m._trip_points[rid]=dict(itinerary_id=iid,leg=n,origin_id=a,destination_id=b)
    if any(None in v["rides"] for v in m._itineraries.values()):
        raise RuntimeError("Incomplete itinerary")
    m._persisted_itineraries=set(m._itineraries)


def save(db,m):
    for owner,key in m._itineraries.keys()-getattr(m,"_persisted_itineraries",set()):
        row=m._itineraries[owner,key]
        db.execute("INSERT INTO itineraries VALUES(?,?,?,?,?)",
                   (row["id"],owner,key,row["digest"],len(row["rides"])))
        for rid in row["rides"]:
            db.execute("""INSERT INTO itinerary_legs(itinerary_id,leg,ride_id,origin_id,destination_id)
                          VALUES(:itinerary_id,:leg,:ride_id,:origin_id,:destination_id)""",
                       dict(m._trip_points[rid],ride_id=rid))


def check_change(market, ride, target):
    point = market._trip_points.get(ride["id"])
    if not point:
        return
    for rid, other in market._trip_points.items():
        if rid == ride["id"] or other["itinerary_id"] != point["itinerary_id"]:
            continue
        partner = market._requests[rid]
        if partner["status"] == "CANCELLED":
            continue
        if point["leg"] == 1:
            arrival = target + timedelta(minutes=ride["duration_min"])
            second = dt(partner["pickup_at"])
        else:
            arrival = dt(partner["pickup_at"]) + timedelta(minutes=partner["duration_min"])
            second = target
        if arrival > second:
            raise Problem(409,"Pickup change would overlap the other leg")
