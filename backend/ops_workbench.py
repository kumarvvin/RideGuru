# SPDX-License-Identifier: AGPL-3.0-only
"""Operations workbench (#134): find any ride or person, live or archived, a page at a time.

Mixed into CommunityMarket next to StaffConsole. Read-only: the only actions it offers are the
existing recovery ones (POST /requests/{id}/retry), with the ride's version, so a stale screen or a
repeated click fails safely in the code that already guards them. It never transfers an active trip.

Rules
- Booking reference: "RB-" and the first 8 hex digits of the ride's id, upper case. It is derived,
  never stored, so it is the same after a restart, in the archive and on every screen; the internal
  id and the invoice number (RG-YYYYMMDD-XXXXXXXX, same 8 digits) are unchanged.
- Filters are exact and validated; an unknown filter is refused, not ignored. Search matches a
  booking reference, a ride id, or a person's id or username; never an address.
- Pages are at most 100 rows and start at most 5,000 rows in; past that, narrow the filters.
- Live rides come from the working set and archived ones from the database, merged in pickup order.
  If the archive can't be read, totals are null and `complete` is false: unknown, never zero.
- Dates are local calendar days in the given IANA time zone (default America/Chicago).
"""
import re
import sqlite3
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .app import Problem, dt

STATUSES = ("REQUESTED", "RECOVERY_PENDING", "ASSIGNED", "IN_PROGRESS", "COMPLETED", "CANCELLED", "EXPIRED")
WAITING = ("REQUESTED", "RECOVERY_PENDING", "ASSIGNED")          # can be late: the trip hasn't started
VEHICLES = ("SEDAN", "COMFORT", "XL", "SUV", "PREMIUM")
AIRPORTS = ("IAH", "HOU")
PROFILES = ("PERSONAL", "BUSINESS")
FLAGS = ("late", "recovery", "unassigned", "no_driver", "safety")
WINDOWS = ("today", "last_24h", "last_7d")
RIDER_STATES = ("NO_TRIPS", "HAS_TRIPS", "ACTIVE_TRIP", "DELETED")
DRIVER_STATES = ("BUSY", "HELD", "AVAILABLE", "EXPIRED", "OFFLINE")
VERIFICATION_STATES = ("NEEDS_REVIEW", "PAUSED", "CHECKING", "NOT_STARTED", "NOT_APPROVED", "ACTIVE")
PAGE_MAX, OFFSET_MAX = 100, 5000
LATE_GRACE = timedelta(minutes=5)
DEFAULT_TZ = "America/Chicago"
REF = re.compile(r"RB-([0-9A-F]{8})")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
RIDE_KEYS = {"q", "status", "vehicle", "airport", "profile", "flag", "from", "to", "tz", "sort", "limit", "offset"}
PEOPLE_KEYS = {"kind", "q", "state", "limit", "offset"}
NO_TRANSFER = "An assigned or active trip stays with its driver. If they can't make it, their release starts recovery."


def booking_ref(ride_id):
    return "RB-" + ride_id[:8].upper()


def _only(query, allowed):
    extra = sorted(set(query) - allowed)
    if extra:
        raise Problem(400, "Unknown filter: " + ", ".join(extra))


def _choices(value, allowed, name):
    picked = [v for v in value.split(",") if v]
    if not picked or len(picked) > len(allowed) or any(v not in allowed for v in picked):
        raise Problem(400, f"Invalid {name}")
    return sorted(set(picked))


def _paging(query):
    try:
        limit = int(query.get("limit", 50))
        offset = int(query.get("offset", 0))
    except (TypeError, ValueError):
        raise Problem(400, "limit and offset must be whole numbers")
    if not 1 <= limit <= PAGE_MAX or offset < 0:
        raise Problem(400, f"limit is 1 to {PAGE_MAX}; offset is 0 or more")
    if offset > OFFSET_MAX:
        raise Problem(400, "That page is too far in. Narrow the search with dates or filters.")
    return limit, offset


def _zone(query):
    name = query.get("tz", DEFAULT_TZ)
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_]+(/[A-Za-z_+-]+){0,2}", name) or len(name) > 64:
        raise Problem(400, "Invalid time zone")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise Problem(400, "Invalid time zone")


def _day_start(day, zone, name):
    if not DAY.fullmatch(day or ""):
        raise Problem(400, f"{name} must be a date, YYYY-MM-DD")
    try:
        d = datetime.strptime(day, "%Y-%m-%d").date()
    except ValueError:
        raise Problem(400, f"{name} must be a date, YYYY-MM-DD")
    return datetime.combine(d, time(0), zone)


class OpsWorkbench:

    # ---------- people lookups ----------
    def _ids_named(self, text):
        """Account ids whose id or username is this text (case ignored). The quick demo has ids only."""
        t = text.lower()
        ids = {i for i in self._known_people() if i.lower() == t}
        ids |= {i for i, a in getattr(self, "_accounts", {}).items() if str(a.get("username", "")).lower() == t}
        return ids

    def _known_people(self):
        accounts = getattr(self, "_accounts", None)
        if accounts is not None:                       # signed-in mode: the registered accounts
            return {i: a.get("role") for i, a in accounts.items()}
        from .community_market import DEMO_ACTORS
        return {i: role for i, (_, role) in DEMO_ACTORS.items()}

    # ---------- rides ----------
    def _ride_filters(self, query):
        _only(query, RIDE_KEYS)
        spec, live = {}, []
        q = (query.get("q") or "").strip()
        if len(q) > 80:
            raise Problem(400, "Search is at most 80 characters")
        if q:
            ref = REF.fullmatch(q.upper())
            if ref:
                spec["id_prefix"] = ref.group(1).lower()
            elif UUID.fullmatch(q.lower()):
                spec["ids"] = [q.lower()]
            else:
                spec["person"] = sorted(self._ids_named(q)) or ["\0none"]
        if query.get("status"):
            spec["status"] = _choices(query["status"], STATUSES, "status")
        for key, allowed in (("vehicle", VEHICLES), ("airport", AIRPORTS), ("profile", PROFILES)):
            if query.get(key):
                if query[key] not in allowed:
                    raise Problem(400, f"Invalid {key}")
                spec[key] = query[key]
        zone = _zone(query)
        if query.get("from"):
            spec["since"] = _day_start(query["from"], zone, "from").isoformat()
        if query.get("to"):
            spec["before"] = (_day_start(query["to"], zone, "to") + timedelta(days=1)).isoformat()
        if "since" in spec and "before" in spec and dt(spec["since"]) >= dt(spec["before"]):
            raise Problem(400, "from must be on or before to")
        flags = _choices(query["flag"], FLAGS, "flag") if query.get("flag") else []
        if query.get("sort", "newest") not in ("newest", "oldest"):
            raise Problem(400, "sort is newest or oldest")
        return spec, flags, query.get("sort", "newest") == "newest"

    def _ride_flags(self, r, now):
        out = []
        if r["status"] in WAITING and dt(r["pickup_at"]) + LATE_GRACE < now:
            out.append("late")
        if r["status"] == "RECOVERY_PENDING":
            out.append("recovery")
        if r["status"] == "REQUESTED":
            out.append("unassigned")
        if r["status"] == "RECOVERY_PENDING" and r.get("recovery_status") == "SUPPORT_REQUIRED" or \
                r["status"] == "REQUESTED" and self._request_view(r, share_readiness=False).get("dispatch_status") == "SUPPORT_REQUIRED":
            out.append("no_driver")
        if r.get("safety_review_required"):
            out.append("safety")
        return out

    def _live_match(self, r, spec, flags, now):
        if "id_prefix" in spec and not r["id"].startswith(spec["id_prefix"] + "-"):
            return False
        if "ids" in spec and r["id"] not in spec["ids"]:
            return False
        if "person" in spec and r["passenger"] not in spec["person"] and r.get("driver") not in spec["person"]:
            return False
        if "status" in spec and r["status"] not in spec["status"]:
            return False
        for key in ("vehicle", "airport"):
            if key in spec and r.get(key) != spec[key]:
                return False
        if "profile" in spec and (r.get("trip_profile") or {}).get("kind", "PERSONAL") != spec["profile"]:
            return False
        if "since" in spec and dt(r["pickup_at"]) < dt(spec["since"]):
            return False
        if "before" in spec and dt(r["pickup_at"]) >= dt(spec["before"]):
            return False
        return not flags or set(flags) <= set(self._ride_flags(r, now))

    def _work_row(self, r, now, archived):
        return {**self._ride_row(r), "booking_ref": booking_ref(r["id"]), "version": r.get("version"),
                "profile": (r.get("trip_profile") or {}).get("kind", "PERSONAL"),
                "flags": [] if archived else self._ride_flags(r, now), "archived": archived}

    def admin_ride_search(self, query):
        spec, flags, newest = self._ride_filters(query)
        limit, offset = _paging(query)
        now = self.clock()
        live = [r for r in self._requests.values() if self._live_match(r, spec, flags, now)]
        complete, archived_total, keys = True, 0, []
        if not flags:                     # archived rides are finished: no flag applies to them
            try:
                archived_total, keys = self._archived().search(spec, newest, offset + limit)
            except sqlite3.Error:
                complete, archived_total = False, None
        order = [(dt(r["pickup_at"]), r["id"], False) for r in live]
        order += [(dt(p), i, True) for i, p in keys if i not in self._requests]
        order.sort(key=lambda k: (k[0], k[1]), reverse=newest)
        picked = order[offset:offset + limit]
        past = [{"id": i} for _, i, old in picked if old]
        with self._with_history(past):
            items = [self._work_row(self._requests[i], now, old) for _, i, old in picked if i in self._requests]
        return {"items": items, "total": None if archived_total is None else len(live) + archived_total,
                "live": len(live), "archived": archived_total, "offset": offset, "limit": limit,
                "complete": complete, "as_of": now.isoformat()}

    def _ride_actions(self, uid, r):
        """What this staff member may do with this ride, using the existing recovery endpoints only."""
        if r["status"] in ("ASSIGNED", "IN_PROGRESS"):
            return [{"action": "transfer", "allowed": False, "blocked_reason": NO_TRANSFER}]
        if r["status"] != "RECOVERY_PENDING" or "recovery.act" not in self.staff_caps(uid):
            return []
        now = self.clock()
        state = self._dispatch_state.get(r["id"], {"rounds": 0, "next_retry_at": now.isoformat()})
        blocked = None
        if state["rounds"] >= 3:
            blocked = "Retry limit reached; support review required"
        elif dt(state["next_retry_at"]) > now:
            blocked = "Next retry after " + state["next_retry_at"]
        elif any(i["request"] == r["id"] and i["active"] for i in self._invites.values()):
            blocked = "Replacement search already active"
        return [{"action": "retry", "method": "POST", "path": f"/requests/{r['id']}/retry", "expected_version": r["version"],
                 "allowed": blocked is None, "blocked_reason": blocked}]

    def _workbench_detail(self, uid, r, timeline):
        car = r.get("trip_vehicle")
        released = [e for e in timeline if str(e.get("type", "")).startswith("RELEASE_")]
        return {"booking_ref": booking_ref(r["id"]), "version": r.get("version"), "flags": self._ride_flags(r, self.clock()),
                "car": {k: car[k] for k in ("make", "model", "model_year", "color", "plate", "body") if k in car} if car else None,
                "recovery": {"status": r.get("recovery_status"), "reason": released[-1]["type"][len("RELEASE_"):] if released else None}
                if r["status"] == "RECOVERY_PENDING" or r.get("recovery_status") else None,
                "allowed_actions": self._ride_actions(uid, r)}

    # ---------- dashboard ----------
    def _driver_state(self, d, now, busy):
        a = self._availability.get(d, {})
        declared = bool(a.get("available"))
        current = declared and a.get("until", "") > now.isoformat()
        issues = self._driver_issues(d)
        if d in busy:
            state = "BUSY"
        elif issues:
            state = "HELD"
        elif current:
            state = "AVAILABLE"
        elif declared:
            state = "EXPIRED"
        else:
            state = "OFFLINE"
        return state, current, issues

    def _driver_ids(self):
        people = {i for i, role in self._known_people().items() if role == "driver"}
        deleted = {i for i, a in getattr(self, "_accounts", {}).items() if a.get("status") == "DELETED"}
        return sorted((people | set(self._profiles) | set(getattr(self, "_verifications", {}))) - deleted)

    def admin_dashboard(self, query):
        _only(query, {"window", "tz"})
        window = query.get("window", "today")
        if window not in WINDOWS:
            raise Problem(400, "window is today, last_24h or last_7d")
        zone = _zone(query)
        now = self.clock()
        midnight = datetime.combine(now.astimezone(zone).date(), time(0), zone)
        start, end = {"today": (midnight, midnight + timedelta(days=1)), "last_24h": (now - timedelta(hours=24), now),
                      "last_7d": (midnight - timedelta(days=6), midnight + timedelta(days=1))}[window]
        counts = {s: 0 for s in STATUSES}
        late = 0
        for r in self._requests.values():
            if start <= dt(r["pickup_at"]) < end:
                counts[r["status"]] = counts.get(r["status"], 0) + 1
                late += "late" in self._ride_flags(r, now)
        complete = True
        try:
            for s, n in self._archived().window_counts(start.isoformat(), end.isoformat()).items():
                counts[s] = counts.get(s, 0) + n
        except sqlite3.Error:
            complete = False
        ended = counts["COMPLETED"] + counts["CANCELLED"] + counts["EXPIRED"]
        unknown = None if not complete else 0
        rides = {"awaiting_driver": counts["REQUESTED"], "recovery": counts["RECOVERY_PENDING"], "assigned": counts["ASSIGNED"],
                 "in_progress": counts["IN_PROGRESS"], "late": late,
                 "completed": counts["COMPLETED"] if complete else unknown, "cancelled": counts["CANCELLED"] if complete else unknown,
                 "expired": counts["EXPIRED"] if complete else unknown, "total": sum(counts.values()) if complete else unknown,
                 "completion_percent": round(100 * counts["COMPLETED"] / ended) if complete and ended else None}
        busy = {r["driver"] for r in self._requests.values() if r.get("driver") and r["status"] in ("ASSIGNED", "IN_PROGRESS")}
        drivers = {s.lower(): 0 for s in DRIVER_STATES}
        reasons, declared = {}, 0
        for d in self._driver_ids():
            state, current, issues = self._driver_state(d, now, busy)
            drivers[state.lower()] += 1
            declared += current
            if state == "HELD":
                for i in issues:
                    reasons[i] = reasons.get(i, 0) + 1
        drivers.update(total=sum(drivers.values()), declared_available=declared, eligible_available=drivers["available"],
                       unavailable_reasons=dict(sorted(reasons.items())))
        return {"window": {"name": window, "start": start.isoformat(), "end": end.isoformat(), "tz": str(zone)},
                "as_of": now.isoformat(), "complete": complete, "rides": rides, "drivers": drivers,
                "rules": {"late": "Not started more than 5 minutes after pickup time", "window": "Rides by pickup time",
                          "drivers": "Right now: each driver counted once, busy, then held, then available, expired or offline"}}

    # ---------- people ----------
    def admin_people_search(self, uid, query):
        _only(query, PEOPLE_KEYS)
        kind = query.get("kind", "rider")
        if kind not in ("rider", "driver"):
            raise Problem(400, "kind is rider or driver")
        limit, offset = _paging(query)
        q = (query.get("q") or "").strip().lower()
        if len(q) > 64:
            raise Problem(400, "Search is at most 64 characters")
        states = RIDER_STATES if kind == "rider" else DRIVER_STATES + VERIFICATION_STATES
        state = query.get("state")
        if state and state not in states:
            raise Problem(400, "Invalid state")
        now = self.clock()
        accounts = getattr(self, "_accounts", {})
        complete = True
        try:
            past_riders, past_drivers = self._archived().people_index()
            past_done = self._archived().people()["drivers"]
        except sqlite3.Error:
            past_riders, past_drivers, past_done, complete = {}, set(), {}, False
        rows = []
        if kind == "rider":
            ids = {i for i, role in self._known_people().items() if role == "passenger"}
            ids |= {r["passenger"] for r in self._requests.values()} | set(past_riders)
            for i in ids:
                mine = [r for r in self._requests.values() if r["passenger"] == i]
                n, done, ended, last = past_riders.get(i, (0, 0, 0, None))
                active = sum(1 for r in mine if r["status"] not in ("COMPLETED", "CANCELLED", "EXPIRED"))
                rides = n + len(mine)
                lasts = [r["pickup_at"] for r in mine] + ([last] if last else [])
                deleted = accounts.get(i, {}).get("status") == "DELETED"
                rows.append({"id": i, "username": None if deleted else accounts.get(i, {}).get("username"),
                             "state": "DELETED" if deleted else "ACTIVE_TRIP" if active else "HAS_TRIPS" if rides else "NO_TRIPS",
                             "rides": rides, "completed": done + sum(r["status"] == "COMPLETED" for r in mine),
                             "cancelled": ended + sum(r["status"] in ("CANCELLED", "EXPIRED") for r in mine), "active": active,
                             "last_pickup_at": max(lasts, key=dt) if lasts else None})
        else:
            busy = {r["driver"] for r in self._requests.values() if r.get("driver") and r["status"] in ("ASSIGNED", "IN_PROGRESS")}
            for d in sorted(set(self._driver_ids()) | past_drivers):
                st, current, issues = self._driver_state(d, now, busy)
                try:
                    verification = self.verification(d)["status"] if getattr(self, "VERIFICATION", True) else None
                except Problem:
                    verification = None
                done = sum(1 for r in self._requests.values() if r.get("driver") == d and r["status"] == "COMPLETED")
                rows.append({"id": d, "username": accounts.get(d, {}).get("username"), "state": st, "available": current,
                             "verification": verification, "issues": issues,
                             "completed": done + past_done.get(d, {}).get("completed", 0),
                             "active": sum(1 for r in self._requests.values() if r.get("driver") == d and r["status"] in ("ASSIGNED", "IN_PROGRESS"))})
        if q:
            rows = [r for r in rows if r["id"].lower().startswith(q) or (r["username"] or "").lower().startswith(q)]
        if state:
            rows = [r for r in rows if r["state"] == state or r.get("verification") == state]
        rows.sort(key=lambda r: r["id"])
        return {"items": rows[offset:offset + limit], "total": len(rows), "offset": offset, "limit": limit,
                "complete": complete, "as_of": now.isoformat(), "kind": kind}
