# SPDX-License-Identifier: AGPL-3.0-only
"""Emergency contacts and SOS during a ride (#90). Riders and drivers.

- Up to 3 emergency contacts per person: a name and a fictional test number (555-0100 to
  555-0199, the same rule as phone sign-in). Only the owner sees them, with the number shown
  as a hint (•••-0142). Removing a contact means they get no later alerts.
- SOS on a live ride (assigned or in progress) opens an alert, makes a read-only trip link
  (trip_share: areas, driver name, car, live position; never the rider, addresses or prices) and
  sends it to each contact as a SIMULATED text: nothing leaves the machine, the "sent" list is
  kept on the alert so the person can see what went out. It never replaces 911: every answer
  says to call 911 and the apps keep the Call 911 button first.
- "I'm safe" closes the alert and sends a simulated all-clear. Staff with cases.read see the
  open alerts at GET /sos-alerts; a safety reviewer (cases.decide) can close one after checking.
- The trip link stops when the ride ends, like any trip link. The alert stays open until
  the person or staff closes it, so an alert raised just before drop-off isn't lost.
- An SOS doesn't hold the ride or clear live tracking (a safety report does that): the contacts
  need the trip link to keep working.
"""
from copy import deepcopy
from secrets import token_urlsafe

from .app import Problem
from .community_market import fields, new_id, request_id
from .phone_sign_in import hint, normalize
from .trip_share import LINK_TTL, digest

MAX_CONTACTS = 3
NAME_MAX = 40
LIVE = ("ASSIGNED", "IN_PROGRESS")
CALL_911 = "If you are in danger, call 911 now."


class Emergency:
    """Mixed into CommunityMarket. Uses _emergency_contacts (person -> list) and _sos_alerts (id -> alert)."""

    def _emergency_once(self, uid, scope, body, operation):
        key = (uid, scope, request_id(body["request_id"]))
        prior = self._action_keys.get(key)
        if prior:
            if prior[0] != body:
                raise Problem(409, "Request ID reused with different details")
            return deepcopy(prior[1])
        result = operation()
        self._action_keys[key] = (deepcopy(body), deepcopy(result))
        return result

    def _emergency_contact_view(self, c):
        return {"id": c["id"], "name": c["name"], "number_hint": hint(c["number"]), "added_at": c["added_at"]}

    def emergency_contacts(self, uid):
        rows = self._emergency_contacts.get(uid, [])
        return {"contacts": [self._emergency_contact_view(c) for c in rows], "max": MAX_CONTACTS, "synthetic": True}

    def add_contact(self, uid, body):
        fields(body, ("request_id", "name", "number"))

        def operation():
            name = body["name"]
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > NAME_MAX:
                raise Problem(400, f"Give the contact a name of up to {NAME_MAX} characters")
            number = normalize(body["number"])
            rows = self._emergency_contacts.setdefault(uid, [])
            if any(c["number"] == number for c in rows):
                raise Problem(409, "That contact is already saved")
            if len(rows) >= MAX_CONTACTS:
                raise Problem(409, f"You can save up to {MAX_CONTACTS} emergency contacts")
            c = {"id": new_id(), "name": name.strip(), "number": number, "added_at": self.clock().isoformat()}
            rows.append(c)
            self._event("EMERGENCY_CONTACT_ADDED", uid, uid)
            return self._emergency_contact_view(c)
        return self._emergency_once(uid, "emergency-contact", body, operation)

    def remove_contact(self, uid, cid, body):
        fields(body, ("request_id",))

        def operation():
            rows = self._emergency_contacts.get(uid, [])
            if not any(c["id"] == cid for c in rows):
                raise Problem(404, "Contact not found")
            self._emergency_contacts[uid] = [c for c in rows if c["id"] != cid]
            self._event("EMERGENCY_CONTACT_REMOVED", uid, uid)
            return {"removed": cid}
        return self._emergency_once(uid, "emergency-contact-remove:" + cid, body, operation)

    def _sos_view(self, a, staff=False):
        view = {k: deepcopy(a[k]) for k in ("id", "ride_id", "role", "status", "raised_at", "closed_at", "closed_by", "ride_status_at_alert") if k in a}
        view["contacts_alerted"] = len([s for s in a["sent"] if s["kind"] == "ALERT"])
        view["call_911"] = CALL_911
        if staff:
            r = self._requests.get(a["ride_id"])
            view["ride_status"] = r["status"] if r else None
        else:
            view["sent"] = deepcopy(a["sent"])
            view["trip_link_path"] = a.get("trip_link_path")
        return view

    def _sos_ride(self, uid, role, rid):
        r = self._requests.get(rid)
        if not r or not ((role == "passenger" and r["passenger"] == uid) or (role == "driver" and r.get("driver") == uid)):
            raise Problem(404, "Ride not found")
        return r

    def _sos_send(self, a, contacts, kind, text):
        now = self.clock().isoformat()
        for c in contacts:
            a["sent"].append({"to": c["name"], "number_hint": hint(c["number"]), "kind": kind, "text": text, "at": now, "simulated": True})

    def raise_sos(self, uid, role, rid, body):
        fields(body, ("request_id",))
        r = self._sos_ride(uid, role, rid)

        def operation():
            if r["status"] not in LIVE:
                raise Problem(409, "SOS works during a ride. " + CALL_911)
            mine = [a for a in self._sos_alerts.values() if a["ride_id"] == rid and a["by"] == uid and a["status"] == "ACTIVE"]
            if mine:
                return 200, self._sos_view(mine[0])
            contacts = list(self._emergency_contacts.get(uid, []))
            now = self.clock()
            token = token_urlsafe(16)
            # An extra link for this alert; the rider's own shared link (if any) keeps working.
            self._share_links[digest(token)] = {"ride_id": rid, "created_at": now.isoformat(), "expires_at": (now + LINK_TTL).isoformat(), "sos": True}
            a = {"id": new_id(), "ride_id": rid, "by": uid, "role": "RIDER" if role == "passenger" else "DRIVER",
                 "status": "ACTIVE", "raised_at": now.isoformat(), "ride_status_at_alert": r["status"],
                 "trip_link_path": "/t/" + token, "sent": []}
            self._sos_send(a, contacts, "ALERT", "RideGuru test alert: your contact pressed SOS on a ride. Follow the trip: /t/" + token)
            self._sos_alerts[a["id"]] = a
            self._event("SOS_RAISED", rid, uid)
            return 201, self._sos_view(a)
        return self._emergency_once(uid, "sos:" + rid, body, operation)

    def _sos_of(self, uid, aid):
        a = self._sos_alerts.get(aid)
        if not a or a["by"] != uid:
            raise Problem(404, "Alert not found")
        return a

    def mark_safe(self, uid, aid, body):
        fields(body, ("request_id",))
        a = self._sos_of(uid, aid)

        def operation():
            if a["status"] != "ACTIVE":
                raise Problem(409, "This alert is already closed")
            a.update(status="SAFE", closed_at=self.clock().isoformat(), closed_by="SELF")
            self._sos_send(a, self._emergency_contacts.get(uid, []), "ALL_CLEAR", "RideGuru test alert: your contact says they are safe now.")
            self._event("SOS_SAFE", a["ride_id"], uid)
            return self._sos_view(a)
        return self._emergency_once(uid, "sos-safe:" + aid, body, operation)

    def my_alerts(self, uid):
        return [self._sos_view(a) for a in self._sos_alerts.values() if a["by"] == uid]

    def staff_alerts(self):
        rows = sorted(self._sos_alerts.values(), key=lambda a: (a["status"] != "ACTIVE", a["raised_at"]))
        return [self._sos_view(a, staff=True) for a in rows[:200]]

    def staff_close_alert(self, uid, aid, body):
        fields(body, ("request_id",))
        a = self._sos_alerts.get(aid)
        if not a:
            raise Problem(404, "Alert not found")

        def operation():
            if a["status"] != "ACTIVE":
                raise Problem(409, "This alert is already closed")
            a.update(status="CLOSED_BY_STAFF", closed_at=self.clock().isoformat(), closed_by="STAFF")
            self._event("SOS_CLOSED", a["ride_id"], uid)
            return self._sos_view(a, staff=True)
        return self._emergency_once(uid, "sos-close:" + aid, body, operation)
