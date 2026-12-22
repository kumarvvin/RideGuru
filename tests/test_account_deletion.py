# SPDX-License-Identifier: AGPL-3.0-only
"""#89: a rider or driver deletes their account; refused while a ride or money is open."""
import unittest

from tests import test_community_pilot as _base
from tests.test_community_pilot import SECRET


class AccountDeletionTests(_base.PilotTests):
    # borrowed from the provider sign-in tests, which this test calls as plain functions
    from tests.test_provider_sign_in import ProviderSignInTests as _P
    start, provider_page, exchange = _P.start, _P.provider_page, _P.exchange
    del _P

    def delete(self, who, expected=200, confirm="DELETE"):
        return self.post(who, "/account/delete", {"request_id": self.token(), "confirm": confirm}, expected)

    def test_rider_deletes_sessions_end_and_sign_in_fails(self):
        self.post("rider-test", "/emergency-contacts", {"request_id": self.token(), "name": "Test Contact", "number": "713-555-0142"}, 201)
        uid = self.actors["rider-test"]
        self.bad(400, lambda: self.delete("rider-test", confirm="yes"))
        self.assertTrue(self.delete("rider-test")["deleted"])
        self.bad(401, lambda: self.get("rider-test", "/requests"))                     # the session ended
        self.post(None, "/auth/login", {"username": "rider-test", "password": SECRET}, 401)
        self.reopen()
        account = self.inner()._accounts[uid]
        self.assertEqual(account["status"], "DELETED")
        self.assertNotIn("password_hash", account)
        self.assertTrue(account["username"].startswith("deleted-"))
        self.assertNotIn(uid, self.inner()._emergency_contacts)
        self.register("rider-test", "passenger")                                      # the name is free again: a new account
        self.assertNotEqual(self.actors["rider-test"], uid)

    def test_refused_while_a_ride_is_booked_then_allowed(self):
        self.approve()
        r = self.request()
        self.bad(409, lambda: self.delete("rider-test"))
        self.action(r, "rider-test", "cancel")
        self.delete("rider-test")

    def test_driver_with_unpaid_earnings_is_refused_and_ride_history_is_kept(self):
        r = self.assigned()
        self.bad(409, lambda: self.delete("driver-test"))                             # a ride is assigned
        self.complete(r)
        self.bad(409, lambda: self.delete("driver-test"))                             # earnings not paid out
        self.post("review-test", f"/finance/{r['id']}/payout", {"request_id": self.token(), "decision": "PAY_TEST"})
        driver = self.actors["driver-test"]
        self.delete("driver-test")
        past = self.get("rider-test", "/requests")
        self.assertEqual(next(x for x in past if x["id"] == r["id"])["status"], "COMPLETED")   # rides kept
        self.assertEqual(self.payinfo(r)["state"], "CAPTURED")                                  # ledger kept
        self.reopen()
        m = self.inner()
        self.assertFalse(m._available(driver, m._requests[r["id"]]))                         # never matched again

    def test_google_account_deleted_then_the_same_person_gets_a_new_account(self):
        from tests.test_provider_sign_in import ProviderSignInTests as P
        code, first = P.sign_in(self)
        self.assertEqual(code, 201)
        self.tokens["g"] = first["token"]
        self.delete("g")
        self.bad(401, lambda: self.get("g", "/requests"))
        code, again = P.sign_in(self)
        self.assertEqual((code, again["new_account"]), (201, True))      # never the deleted account
        self.assertNotEqual(again["account"]["id"], first["account"]["id"])
        old = self.inner()._accounts[first["account"]["id"]]
        self.assertEqual(old["status"], "DELETED")
        self.assertFalse(any(row["uid"] == old["id"] for row in self.inner()._identities.values()))

    def inner(self):
        self.get("review-test", "/safety-cases")           # loads the working set
        return self.market._cache.m

    def test_team_accounts_cannot_delete_themselves(self):
        self.bad(403, lambda: self.delete("review-test"))


for _name in [n for n in dir(_base.PilotTests) if n.startswith("test_")]:
    setattr(AccountDeletionTests, _name, None)

if __name__ == "__main__":
    unittest.main()
