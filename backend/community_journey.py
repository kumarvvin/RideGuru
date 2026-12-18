# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic journey coordination. No GPS, actual authentication or emergency dispatch."""
from datetime import timedelta
from hashlib import pbkdf2_hmac
from hmac import compare_digest
import re
import secrets

from .app import Problem, dt
from .community_recovery import NO_SHOW_GRACE_MIN

PIN_TTL = timedelta(minutes=10)
PIN_REISSUE = timedelta(seconds=30)
MAX_PIN_ATTEMPTS = 5
MAX_PIN_ISSUES = 3
DRIVER_FRESH = timedelta(minutes=30)
RIDER_FRESH = timedelta(minutes=15)
RIDER_STAGES = {
    "CITY": ("WALKING_TO_PICKUP", "READY_AT_PICKUP"),
    "TO_AIRPORT": ("WAITING_AT_HOME", "READY_AT_PICKUP"),
    "FROM_AIRPORT": ("IMMIGRATION", "BAGGAGE_CLAIM", "WALKING_TO_PICKUP", "READY_AT_PICKUP"),
}

def pin_digest(pin, salt):
    return pbkdf2_hmac("sha256",pin.encode(),bytes.fromhex(salt),120_000).hex()

def fresh(stamp,now,limit):
    return bool(stamp and timedelta(0)<=now-dt(stamp)<=limit)

def new_journey():
    return {"driver_stage":"ASSIGNED","attempts":0,"issues":0,"verified":False}

def state_view(j, now):
    """Deliberate allowlist. Never exposes PIN hashes, salts or raw codes."""
    if not j:return {}
    d=j["driver_stage"]
    return {"driver_stage":d,
            "driver_stage_at":j.get("driver_stage_at"),
            "driver_stage_stale":bool(d in ("EN_ROUTE","ARRIVED") and not fresh(j.get("driver_stage_at"),now,DRIVER_FRESH)),
            "passenger_stage":j.get("passenger_stage") if fresh(j.get("passenger_stage_at"),now,RIDER_FRESH) else None,
            "passenger_stage_stale":bool(j.get("passenger_stage") and not fresh(j.get("passenger_stage_at"),now,RIDER_FRESH)),
            "pin_status":"VERIFIED" if j["verified"] else "LOCKED" if j["attempts"]>=MAX_PIN_ATTEMPTS else
            "ACTIVE" if j.get("pin_hash") and now<dt(j["pin_until"]) else "SUPPORT_REQUIRED" if j["issues"]>=MAX_PIN_ISSUES else "NOT_ACTIVE",
            "pin_expires_at":j.get("pin_until") if j.get("pin_hash") else None}

def assert_can_arrive(ride, now, j, stage):
    if ride["status"]!="ASSIGNED" or ride.get("pickup_change_pending") or ride.get("no_show_reported"):
        raise Problem(409,"Pickup is not ready for driver status updates")
    if stage=="EN_ROUTE":
        if j["driver_stage"]=="ARRIVED":
            raise Problem(409,"Arrival already recorded; support is required to correct it")
        if now<dt(ride["pickup_at"])-timedelta(hours=3):
            raise Problem(409,"Too early to approach pickup")
    elif stage=="ARRIVED":
        if j["driver_stage"] not in ("EN_ROUTE","ARRIVED"):
            raise Problem(409,"Record en route before arrival")
        if now<dt(ride["pickup_at"])-timedelta(minutes=30):
            raise Problem(409,"Too early to record arrival")
    else:
        raise Problem(400,"Invalid driver stage")

def issue(j,now):
    if j["driver_stage"]!="ARRIVED" or not fresh(j.get("driver_stage_at"),now,DRIVER_FRESH):
        raise Problem(409,"Assigned driver must report a fresh arrival")
    if j["attempts"]>=MAX_PIN_ATTEMPTS or j["issues"]>=MAX_PIN_ISSUES:
        raise Problem(409,"PIN verification needs support; no bypass available")
    if j.get("pin_issued_at") and now-dt(j["pin_issued_at"])<PIN_REISSUE:
        raise Problem(409,"Wait 30 seconds before generating another PIN")
    code=f"{secrets.randbelow(1_000_000):06d}"
    salt=secrets.token_hex(16)
    j.update(pin_hash=pin_digest(code,salt),pin_salt=salt,pin_issued_at=now.isoformat(),
             pin_until=(now+PIN_TTL).isoformat(),issues=j["issues"]+1)
    return code

def clear_pin(j):
    for key in ("pin_hash","pin_salt","pin_until"):
        j.pop(key,None)

def verify(j, now, code):
    if not isinstance(code,str) or not re.fullmatch(r"[0-9]{6}",code):
        raise Problem(400,"Enter a six-digit pickup PIN")
    if j["driver_stage"]!="ARRIVED" or not fresh(j.get("driver_stage_at"),now,DRIVER_FRESH):
        raise Problem(409,"A fresh arrival is required")
    if j["attempts"]>=MAX_PIN_ATTEMPTS:
        raise Problem(409,"PIN locked; support is required")
    if not j.get("pin_hash") or now>=dt(j["pin_until"]):
        raise Problem(409,"Passenger must generate a valid pickup PIN")
    if not compare_digest(j["pin_hash"],pin_digest(code,j["pin_salt"])):
        j["attempts"]+=1
        if j["attempts"]>=MAX_PIN_ATTEMPTS:clear_pin(j)
        return False
    clear_pin(j)
    j.update(verified=True,driver_stage="IN_PROGRESS",driver_stage_at=now.isoformat())
    j.pop("passenger_stage",None)
    j.pop("passenger_stage_at",None)
    return True

def assert_no_show(j,ride,now,contact_attempted):
    if ride["status"]!="ASSIGNED" or j["driver_stage"]!="ARRIVED" or not j.get("arrived_at") or ride.get("pickup_change_pending") or contact_attempted is not True:
        raise Problem(409,"No-show requires an arrival, confirmed pickup and contact attempt")
    if now<max(dt(j["arrived_at"]),dt(ride["pickup_at"]))+timedelta(minutes=NO_SHOW_GRACE_MIN):
        raise Problem(409,"No-show grace period has not elapsed")
