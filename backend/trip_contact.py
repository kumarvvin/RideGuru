# SPDX-License-Identifier: AGPL-3.0-only
"""Masked contact between a rider and their driver during a trip (sandbox).

Messages: short texts inside the app. Phone numbers and email addresses typed
into a message are hidden, so people can't swap contact details by accident.
Calls: the sandbox gives a proxy number from the fictional 555-0100..0199
range and records a test call; no call is placed. A telephony provider would
replace masked_call() and route the proxy number to the other person.

Only the rider and the assigned driver of a ride can read or send, and only
while it is assigned or in progress (reading stays open for an hour after the
trip ends). A safety review stops new messages and calls.
"""
from datetime import timedelta
from hashlib import sha256
import re

from .app import Problem, dt
from .community_market import fields, new_id

MAX_TEXT = 280
MAX_PER_RIDE = 100
READ_AFTER_END = timedelta(hours=1)
CALL_WINDOW = timedelta(minutes=30)
POLICY = "rideguru-masked-contact-v1"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
NUMBER = re.compile(r"\+?\d(?:[\s().-]*\d){6,}")
KEY = re.compile(r"[A-Za-z0-9_-]{8,80}")


def mask(text):
    hidden = NUMBER.sub("[number hidden]", EMAIL.sub("[email hidden]", text))
    return hidden, hidden != text


class TripContact:
    """Mixed into CommunityMarket. Uses _messages: ride id -> list of rows."""

    def _contact_ride(self, uid, role, rid, sending):
        r = self._requests.get(rid)
        side = "RIDER" if role == "passenger" else "DRIVER" if role == "driver" else None
        if not r or not side or (side == "RIDER" and r["passenger"] != uid) or (side == "DRIVER" and r.get("driver") != uid):
            raise Problem(404, "Ride not found")
        open_now = r["status"] in ("ASSIGNED", "IN_PROGRESS") and not self._safety_block(rid)
        if sending and not open_now:
            raise Problem(409, "Messages and calls are open only during an active trip")
        if not open_now and not sending:
            ended = r.get("completed_at") or r.get("cancelled_at")
            if r["status"] in ("ASSIGNED", "IN_PROGRESS"):
                pass  # under safety review: history stays readable
            elif not ended or self.clock() - dt(ended) > READ_AFTER_END:
                raise Problem(409, "This trip's messages are closed")
        return r, side, open_now

    def _contact_view(self, rows, side, open_now):
        return {"messages": [{"id": m["id"], "from": m["from"], "kind": m["kind"], "text": m["text"], "at": m["at"],
                              "mine": m["from"] == side} for m in rows],
                "can_send": open_now, "policy_version": POLICY, "synthetic": True}

    def trip_messages(self, uid, role, rid):
        _, side, open_now = self._contact_ride(uid, role, rid, False)
        return self._contact_view(self._messages.get(rid, []), side, open_now)

    def _add_message(self, rid, row):
        rows = self._messages.setdefault(rid, [])
        if len(rows) >= MAX_PER_RIDE:
            raise Problem(409, "This trip has reached its message limit")
        rows.append(row)

    def _repeat(self, rid, side, key, kind, text):
        for m in self._messages.get(rid, []):
            if m["from"] == side and m.get("request_id") == key:
                if m["kind"] != kind or (kind == "TEXT" and m["original_digest"] != sha256(text.encode()).hexdigest()):
                    raise Problem(409, "Request ID reused with different details")
                return m
        return None

    def send_message(self, uid, role, rid, body):
        fields(body, ("request_id", "text"))
        key, text = body["request_id"], body["text"]
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise Problem(400, "Invalid request_id")
        if not isinstance(text, str) or not 1 <= len(" ".join(text.split())) <= MAX_TEXT:
            raise Problem(400, f"Write a message of 1 to {MAX_TEXT} characters")
        text = " ".join(text.split())
        r, side, open_now = self._contact_ride(uid, role, rid, True)
        prior = self._repeat(rid, side, key, "TEXT", text)
        if prior:
            return 200, self._contact_view(self._messages[rid], side, open_now)
        shown, masked = mask(text)
        self._add_message(rid, {"id": new_id(), "from": side, "kind": "TEXT", "text": shown, "at": self.clock().isoformat(),
                                "request_id": key, "original_digest": sha256(text.encode()).hexdigest()})
        self._event("TRIP_MESSAGE_SENT", rid, uid)
        view = self._contact_view(self._messages[rid], side, open_now)
        view["masked"] = masked
        return 201, view

    def masked_call(self, uid, role, rid, body):
        fields(body, ("request_id",))
        key = body["request_id"]
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise Problem(400, "Invalid request_id")
        r, side, open_now = self._contact_ride(uid, role, rid, True)
        # A stable fictional proxy number per ride and caller: 555-0100..0199.
        n = int(sha256((rid + side).encode()).hexdigest(), 16)
        proxy = f"+1713555{100 + n % 100:04d}"
        now = self.clock()
        if not self._repeat(rid, side, key, "CALL", ""):
            self._add_message(rid, {"id": new_id(), "from": side, "kind": "CALL", "text": "Test call", "at": now.isoformat(),
                                    "request_id": key})
            self._event("TRIP_TEST_CALL", rid, uid)
        return 200, {"proxy_number": proxy, "display_number": f"(713) 555-{proxy[-4:]}", "valid_until": (now + CALL_WINDOW).isoformat(),
                     "delivery": "SANDBOX", "policy_version": POLICY, "synthetic": True}
