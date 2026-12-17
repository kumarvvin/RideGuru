# SPDX-License-Identifier: AGPL-3.0-only
"""Ephemeral, booking-scoped location adapter for local pilot testing.

Inspired by the separate tracking service boundary, not a scalable LTS. Never
writes coordinates to the booking database, audit or outbox. No external calls.
"""
from datetime import timedelta
from math import isfinite
from threading import RLock
from .app import Problem, dt

FRESH=timedelta(seconds=30)
CONSENT_TTL=timedelta(minutes=30)
MAX_SLOTS=200

def finite(value,low,high,label):
    if type(value) not in (int,float) or not low<=value<=high or not isfinite(value):
        raise Problem(400,"Invalid "+label)
    return float(value)

class LocationBuffer:
    def __init__(self, allow_device=False):
        self.allow_device=bool(allow_device)
        self._lock=RLock()
        self._slots={}
    def _prune(self,now):
        for key in list(self._slots):
            if self._slots[key]["until"]<=now:del self._slots[key]
            else:
                p=self._slots[key].get("point")
                if p and now-dt(p["observed_at"])>FRESH:
                    self._slots[key].pop("point",None)
    def prune(self,now):
        with self._lock:self._prune(now)
    def clear(self,rid):
        with self._lock:
            for key in list(self._slots):
                if key[0]==rid:del self._slots[key]
    def clear_user(self,uid):
        with self._lock:
            for key in list(self._slots):
                if key[1]==uid:del self._slots[key]
    def consent(self,rid,uid,now,share):
        if type(share) is not bool:raise Problem(400,"Boolean consent required")
        k=(rid,uid)
        with self._lock:
            self._prune(now)
            if not share:self._slots.pop(k,None);return {"sharing":False}
            if k not in self._slots and len(self._slots)>=MAX_SLOTS:raise Problem(409,"Local tracking capacity reached")
            # Re-consent clears cached point; exact coordinates never persist.
            self._slots[k]={"until":now+CONSENT_TTL}
            return {"sharing":True,"expires_at":self._slots[k]["until"].isoformat(),"device_enabled":self.allow_device}
    def publish(self,rid,uid,now,body):
        if set(body)!={"lat","lon","accuracy_m","observed_at","source"}:raise Problem(400,"Invalid location update fields")
        source=body["source"]
        if source!="SIMULATOR" and not (source=="DEVICE_TEST" and self.allow_device):
            raise Problem(403,"Device GPS disabled; use synthetic coordinates")
        lat=finite(body["lat"],-90,90,"latitude");lon=finite(body["lon"],-180,180,"longitude")
        accuracy=finite(body["accuracy_m"],0,5000,"accuracy")
        observed=dt(body["observed_at"])
        if observed>now+timedelta(seconds=5) or now-observed>FRESH:raise Problem(409,"Stale or future GPS observation")
        with self._lock:
            self._prune(now);row=self._slots.get((rid,uid))
            if not row:raise Problem(409,"Opt in before sharing location")
            prior=row.get("last_observed")
            if prior and observed<=prior:raise Problem(409,"Duplicate or out-of-order GPS observation")
            if row.get("last_update") and now-row["last_update"]<timedelta(seconds=1):
                raise Problem(429,"Location update rate limited")
            row.update(last_update=now,last_observed=observed,point={"lat":lat,"lon":lon,"accuracy_m":accuracy,"observed_at":observed.isoformat(),"source":source})
            return {"accepted":True,"synthetic":source=="SIMULATOR"}
    def view(self,rid,uid,other,now):
        with self._lock:
            self._prune(now)
            mine=self._slots.get((rid,uid));peer=self._slots.get((rid,other))
            point=peer.get("point") if peer else None
            return {"sharing":bool(mine),"device_enabled":self.allow_device,
                    "peer_status":"FRESH" if point else "STALE_OR_NOT_YET_SHARED" if peer else "NOT_SHARED",
                    "peer_location":dict(point) if point else None}
