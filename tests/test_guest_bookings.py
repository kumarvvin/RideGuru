# SPDX-License-Identifier: AGPL-3.0-only
"""#133: book a ride for another consenting adult. Nothing is requested or charged before they accept."""
import unittest
from datetime import timedelta

from tests import test_community_pilot as _base

KATY = {"lat": 29.7858, "lon": -95.8244, "label": "Test point, Katy"}
WEST = {"lat": 29.7600, "lon": -95.6200, "label": "Test point, West Houston"}


class GuestBookingTests(_base.PilotTests):
    def setUp(self):
        super().setUp()
        self.register("rider-two", "passenger")          # the traveler

    def itinerary(self, minutes=180, **extra):
        return {"origin": KATY, "destination": WEST, "pickup_at": (self.now + timedelta(minutes=minutes)).isoformat(),
                "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 0, **extra}

    def propose(self, traveler="rider-two", expected=201, **it):
        return self.post("rider-test", "/guest-bookings", {"request_id": self.token(), "traveler": traveler,
                                                           "itinerary": self.itinerary(**it)}, expected)

    def received(self):
        return self.get("rider-two", "/guest-bookings")["received"]

    def answer(self, g, accept=True, who="rider-two", **extra):
        return self.post(who, f"/guest-bookings/{g['id']}/answer",
                         {"request_id": self.token(), "expected_version": g["version"], "accept": accept, **extra})

    def sent(self, g):
        return next(x for x in self.get("rider-test", "/guest-bookings")["sent"] if x["id"] == g["id"])

    def test_nothing_is_requested_until_the_traveler_accepts_then_it_is_their_ride(self):
        self.approve()
        g = self.propose()
        self.assertEqual((g["status"], g["you_are"], g["traveler_name"]), ("PENDING", "BOOKER", "rider-two"))
        self.assertGreater(g["price_shown"]["max_total_cents"], 0)
        self.assertEqual(self.get("rider-two", "/requests"), [])
        self.assertEqual(self.get("driver-test", "/invitations"), [])                    # no dispatch before consent
        mine = self.received()[0]
        self.assertEqual((mine["you_are"], mine["booker_name"], mine["price_shown"]), ("TRAVELER", "rider-test", g["price_shown"]))
        body = {"request_id": self.token(), "expected_version": mine["version"], "accept": True, "share_updates": True}
        done = self.post("rider-two", f"/guest-bookings/{g['id']}/answer", body)
        self.assertEqual(done["status"], "ACCEPTED")
        rides = self.get("rider-two", "/requests")
        self.assertEqual((len(rides), rides[0]["booked_by_name"]), (1, "rider-test"))
        self.assertNotIn("booked_by", rides[0])
        self.assertEqual(self.get("rider-test", "/requests"), [])                          # not the booker's ride
        again = self.post("rider-two", f"/guest-bookings/{g['id']}/answer", body)          # a retry of the same answer
        self.assertEqual(again["ride_ids"], done["ride_ids"])
        self.assertEqual(len(self.get("rider-two", "/requests")), 1)                       # still one ride
        self.bad(409, lambda: self.answer({**mine, "version": done["version"]}))           # a second, different answer

        # The driver takes it; the traveler checks out and holds the PIN; the booker sees limited updates.
        rid = rides[0]["id"]
        booker = self.actors["rider-test"]
        self.assertNotIn(booker, str(self.get("driver-test", "/invitations")))           # the driver never sees the booker
        i = self.get("driver-test", "/invitations")[0]
        o = self.post("driver-test", f"/invitations/{i['invitation_id']}/bid",
                      {"request_id": self.token(), "driver_fare_cents": i["suggested_fare_cents"]}, 201)
        self.post("rider-two", f"/requests/{rid}/checkout", {"request_id": self.token(), "offer_id": o["offer_id"], "scenario": "APPROVE_TEST"})
        self.assertNotIn(booker, str(self.get("driver-test", "/assignments")))
        seen = self.sent(g)["rides"][0]
        self.assertEqual(seen["status"], "ASSIGNED")
        self.assertTrue(seen["driver_first_name"])
        for private in ("pin", "plate", "ride_id", "location", "trip_points", "messages"):
            self.assertNotIn(private, seen)
        self.assertEqual(self.sent(g)["ride_ids"], [])                                      # ride IDs are the traveler's
        self.bad(404, lambda: self.post("rider-test", f"/requests/{rid}/cancel", {"request_id": self.token(), "expected_version": 1}))
        self.bad(409, lambda: self.post("rider-test", f"/guest-bookings/{g['id']}/revoke", {"request_id": self.token(), "expected_version": done["version"]}))

        # The traveler can stop sharing at any time.
        view = self.received()[0]
        off = self.post("rider-two", f"/guest-bookings/{g['id']}/sharing", {"request_id": self.token(), "expected_version": view["version"], "share_updates": False})
        self.assertFalse(off["share_updates"])
        self.assertEqual(self.sent(g)["rides"], [])

    def test_sharing_ends_with_the_trip(self):
        self.approve()
        g = self.propose(minutes=90)
        self.answer(self.received()[0], share_updates=True)
        rid = self.get("rider-two", "/requests")[0]["id"]
        i = self.get("driver-test", "/invitations")[0]
        o = self.post("driver-test", f"/invitations/{i['invitation_id']}/bid", {"request_id": self.token(), "driver_fare_cents": i["suggested_fare_cents"]}, 201)
        self.post("rider-two", f"/requests/{rid}/checkout", {"request_id": self.token(), "offer_id": o["offer_id"], "scenario": "APPROVE_TEST"})
        v = lambda: next(x for x in self.get("rider-two", "/requests") if x["id"] == rid)["version"]
        self.now += timedelta(minutes=90)
        for stage in ("EN_ROUTE", "ARRIVED"):
            self.post("driver-test", f"/requests/{rid}/driver-stage", {"request_id": self.token(), "expected_version": v(), "stage": stage})
        pin = self.post("rider-two", f"/requests/{rid}/issue-pin", {"request_id": self.token(), "expected_version": v(), "identity_matched": True})["pin"]
        self.assertNotIn(pin, str(self.get("rider-test", "/guest-bookings")))              # the booker never sees the PIN
        self.post("driver-test", f"/requests/{rid}/start", {"request_id": self.token(), "expected_version": v(), "pin": pin})
        self.now += timedelta(minutes=20)
        self.post("driver-test", f"/requests/{rid}/complete", {"request_id": self.token(), "expected_version": v()})
        seen = self.sent(g)["rides"][0]
        self.assertEqual(set(seen), {"status", "total_cents"})
        self.assertEqual(seen["status"], "COMPLETED")
        self.assertGreater(seen["total_cents"], 0)

    def test_declined_revoked_and_expired_proposals_never_book(self):
        g = self.propose()
        self.answer(self.received()[0], accept=False)
        self.assertEqual(self.sent(g)["status"], "DECLINED")
        g = self.propose()
        self.post("rider-test", f"/guest-bookings/{g['id']}/revoke", {"request_id": self.token(), "expected_version": g["version"]})
        self.bad(409, lambda: self.answer(self.sent(g) | {"version": g["version"] + 1}))
        g = self.propose(minutes=600)
        self.now += timedelta(hours=25)
        self.login("rider-two"); self.login("rider-test")                                  # sessions expire too
        mine = next(x for x in self.received() if x["id"] == g["id"])
        self.assertEqual(mine["status"], "EXPIRED")
        self.bad(409, lambda: self.answer(mine))
        self.assertEqual(self.get("rider-two", "/requests"), [])

    def test_refusals(self):
        self.bad(409, lambda: self.propose(traveler="rider-test"))                          # yourself
        self.bad(404, lambda: self.propose(traveler="nobody-here"))
        self.bad(404, lambda: self.propose(traveler="driver-test"))                         # not a rider account
        self.bad(409, lambda: self.propose(minutes=45))                                     # too soon: they book it
        self.bad(400, lambda: self.propose(trip_profile={"kind": "BUSINESS"}))              # the traveler's choice
        self.bad(400, lambda: self.propose(driver_id="driver-test"))
        g = self.propose()
        self.bad(409, lambda: self.answer({**self.received()[0], "version": 99}))
        self.bad(404, lambda: self.answer(g, who="rider-test"))                             # the booker can't accept
        self.bad(404, lambda: self.post("rider-two", f"/guest-bookings/{g['id']}/revoke",
                                        {"request_id": self.token(), "expected_version": g["version"]}))

    def test_price_rise_since_it_was_shown_needs_a_fresh_proposal(self):
        g = self.propose()
        self.get("review-test", "/admin/me")
        stored = self.market._cache.m._guest_bookings[g["id"]]
        stored["price_shown"]["max_total_cents"] -= 1                                       # as if prices rose since
        self.bad(409, lambda: self.answer(self.received()[0]))
        self.assertEqual(self.get("rider-two", "/requests"), [])

    def test_a_deleted_account_ends_pending_proposals(self):
        g = self.propose()
        self.post("rider-two", "/account/delete", {"request_id": self.token(), "confirm": "DELETE"})
        self.assertEqual(self.sent(g)["status"], "EXPIRED")


for _name in [n for n in dir(_base.PilotTests) if n.startswith("test_")]:
    setattr(GuestBookingTests, _name, None)

if __name__ == "__main__":
    unittest.main()
