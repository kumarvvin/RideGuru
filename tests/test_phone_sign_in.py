# SPDX-License-Identifier: AGPL-3.0-only
"""Phone-code sign-in (sandbox): test numbers only, codes expire, wrong codes are limited."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest

from backend.app import Problem
from backend.community_store import SQLiteMarket
from backend.phone_sign_in import normalize


class PhoneSignIn(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "pilot.sqlite3"
        self.now = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
        self.market = SQLiteMarket(self.path, lambda: self.now, mode="pilot")

    def post(self, path, body, token=None):
        return self.market.pilot_dispatch("POST", path, token, body)

    def start(self, phone="(713) 555-0142"):
        status, res = self.post("/auth/phone/start", {"phone": phone})
        self.assertEqual(status, 201, res)
        return res

    def verify(self, challenge, code=None, role="passenger"):
        return self.post("/auth/phone/verify", {"challenge_id": challenge["challenge_id"],
                                                "code": code or challenge["sandbox_code"], "role": role})

    def test_only_fictional_numbers(self):
        self.assertEqual(normalize("+1 713 555 0100"), "+17135550100")
        self.assertEqual(normalize("713.555.0199"), "+17135550199")
        for real in ("713 555 0200", "713 555 1234", "713 221 0142", "555-0142", "+44 20 7946 0142", "abc"):
            with self.assertRaises(Problem, msg=real):
                normalize(real)

    def test_new_number_creates_account_then_signs_back_in(self):
        first = self.start()
        self.assertTrue(first["new_account"])
        self.assertEqual((first["delivery"], first["phone_hint"]), ("SANDBOX", "•••-0142"))
        self.assertRegex(first["sandbox_code"], r"^\d{6}$")
        status, session = self.verify(first, role="driver")
        self.assertEqual(status, 200, session)
        self.assertTrue(session["new_account"])
        self.assertEqual(session["account"]["role"], "driver")
        status, me = self.market.pilot_dispatch("GET", "/auth/me", session["token"], {})
        self.assertEqual((status, me["id"]), (200, session["account"]["id"]))
        # Same number later (written differently): the same account, role unchanged.
        again = self.start("+17135550142")
        self.assertFalse(again["new_account"])
        status, back = self.verify(again, role="passenger")
        self.assertEqual((status, back["new_account"], back["account"]["id"], back["account"]["role"]),
                         (200, False, session["account"]["id"], "driver"))

    def test_number_and_code_are_never_stored(self):
        challenge = self.start()
        self.verify(challenge)
        dump = "\n".join(str(row) for row in sqlite3.connect(self.path).execute("SELECT * FROM entities"))
        dump += "\n".join(str(row) for row in sqlite3.connect(self.path).execute("SELECT * FROM audit"))
        for secret in ("7135550142", "713-555-0142", challenge["sandbox_code"]):
            self.assertNotIn(secret, dump)

    def test_wrong_codes_are_limited(self):
        challenge = self.start()
        wrong = "000000" if challenge["sandbox_code"] != "000000" else "111111"
        for _ in range(4):
            self.assertEqual(self.verify(challenge, wrong)[0], 401)
        status, res = self.verify(challenge, wrong)
        self.assertEqual(status, 401)
        self.assertIn("Too many wrong codes", res["error"])
        self.assertEqual(self.verify(challenge)[0], 401, "the right code no longer works after 5 misses")

    def test_codes_expire_and_are_single_use(self):
        challenge = self.start()
        self.assertEqual(self.verify(challenge)[0], 200)
        self.assertEqual(self.verify(challenge)[0], 401, "a code works once")
        late = self.start("713 555 0143")
        self.now += timedelta(minutes=5)
        self.assertEqual(self.verify(late)[0], 401)

    def test_a_new_code_replaces_the_old_one(self):
        old = self.start()
        new = self.start()
        self.assertEqual(self.verify(old)[0], 401)
        self.assertEqual(self.verify(new)[0], 200)

    def test_requests_per_number_are_limited(self):
        for _ in range(5):
            self.start("713 555 0150")
        status, res = self.post("/auth/phone/start", {"phone": "713 555 0150"})
        self.assertEqual(status, 429, res)
        self.start("713 555 0151")  # another number is unaffected
        self.now += timedelta(minutes=16)
        self.start("713 555 0150")

    def test_phone_accounts_have_no_password(self):
        challenge = self.start()
        _, session = self.verify(challenge)
        name = session["account"]["username"]
        self.assertRegex(name, r"^phone-0142-[0-9a-f]{4}$")
        status, _ = self.post("/auth/login", {"username": name, "password": "x" * 12})
        self.assertEqual(status, 401)


if __name__ == "__main__":
    unittest.main()
