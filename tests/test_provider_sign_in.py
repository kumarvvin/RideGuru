# SPDX-License-Identifier: AGPL-3.0-only
"""#126: Continue with Google / Apple for passengers, against synthetic providers only."""
import json
import unittest
from datetime import timedelta
from unittest.mock import patch

from backend import id_tokens, provider_sign_in as ps
from backend.pilot_market import PilotMarket
from tests import test_community_pilot as _base

TERMS = ps.TERMS_VERSION


class ProviderSignInTests(_base.PilotTests):
    # ---------- helpers ----------
    def start(self, provider="google", purpose="SIGN_IN"):
        return self.post(None, "/auth/provider/start", {"provider": provider, "purpose": purpose}, 201)

    def provider_page(self, attempt, person="test-rider-1", consent=True):
        return self.post(None, "/auth/provider/synthetic", {"provider": attempt["provider"], "nonce": attempt["nonce"],
                                                            "test_user": person, "consent": consent})

    def exchange(self, attempt, token, **extra):
        return self.result(None, "POST", "/auth/provider/exchange",
                           {"provider": attempt["provider"], "state": attempt["state"], "id_token": token, **extra})

    def sign_in(self, provider="google", person="test-rider-1", **extra):
        attempt = self.start(provider)
        page = self.provider_page(attempt, person)
        extra.setdefault("terms_version", TERMS)
        if "user" in page:
            extra.setdefault("name", page["user"]["name"])
        return self.exchange(attempt, page["id_token"], **extra)

    def forged(self, provider="google", key=None, **changes):
        """A token signed outside the provider page, for the negative cases."""
        attempt = self.start(provider)
        c, now = ps.PROVIDERS[provider], int(self.now.timestamp())
        nonce = ps._digest(attempt["nonce"]) if c["hashed_nonce"] else attempt["nonce"]
        claims = {"iss": c["synthetic_issuer"], "aud": c["client_id"], "sub": "000forged", "iat": now, "exp": now + 600,
                  "nonce": nonce, "email": "forged@example.test"}
        header = changes.pop("header", None)
        claims.update(changes)
        claims = {k: v for k, v in claims.items() if v is not None}
        return attempt, id_tokens.sign(key or ps.synthetic_keys(provider)[0], claims, header)

    def as_user(self, res):
        self.tokens["p"] = res["token"]
        return "p"

    # ---------- new and returning ----------
    def test_first_sign_in_creates_one_passenger_and_returning_reaches_it(self):
        code, first = self.sign_in()
        self.assertEqual((code, first["new_account"], first["account"]["role"]), (201, True, "passenger"))
        self.assertEqual(first["account"]["display_name"], "Test Rider One")
        code, again = self.sign_in()
        self.assertEqual((code, again["new_account"], again["account"]["id"]), (200, False, first["account"]["id"]))
        methods = self.get(self.as_user(again), "/auth/methods")
        self.assertEqual((methods["password"], methods["text_code"], [p["provider"] for p in methods["providers"]]),
                         (False, False, ["google"]))
        self.assertEqual(methods["terms"]["version"], TERMS)
        self.assertEqual(methods["providers"][0]["account_hint"], "t•••@example.test")

    def test_apple_name_comes_once_and_relay_email_is_kept_private(self):
        code, first = self.sign_in("apple")
        self.assertEqual((code, first["account"]["display_name"]), (201, "Test Rider One"))
        attempt = self.start("apple")
        page = self.provider_page(attempt)
        self.assertNotIn("user", page)                     # returning Apple user: no name this time
        code, again = self.exchange(attempt, page["id_token"])
        self.assertEqual((code, again["account"]["id"], again["account"]["display_name"]),
                         (200, first["account"]["id"], "Test Rider One"))
        row = self.get(self.as_user(again), "/auth/methods")["providers"][0]
        self.assertTrue(row["private_relay"])
        self.assertTrue(row["account_hint"].endswith("@privaterelay.appleid.test"))

    def test_new_account_needs_the_terms_and_name_can_be_set_later(self):
        code, res = self.sign_in("google", "test-rider-2", terms_version=None)
        self.assertEqual(code, 409)
        self.assertEqual(res["terms_version"], TERMS)
        code, res = self.sign_in("google", "test-rider-2", terms_version="old-terms")
        self.assertEqual(code, 409)
        attempt = self.start("apple")
        page = self.provider_page(attempt, "test-rider-3")
        code, res = self.exchange(attempt, page["id_token"], terms_version=TERMS)   # Apple name not passed on
        self.assertEqual((code, res["account"]["display_name"]), (201, None))
        who = self.as_user(res)
        self.assertEqual(self.post(who, "/auth/profile", {"name": "Test Rider Three"})["display_name"], "Test Rider Three")
        self.bad(400, lambda: self.post(who, "/auth/profile", {"name": "<b>x</b>"}))

    def test_cancel_or_denied_consent_signs_nobody_in(self):
        attempt = self.start()
        page = self.provider_page(attempt, consent=False)
        self.assertEqual(page, {"outcome": "CANCELLED", "synthetic": True})
        self.assertNotIn("id_token", page)

    # ---------- the token is checked, not trusted ----------
    def refused(self, attempt, token):
        code, res = self.exchange(attempt, token, terms_version=TERMS)
        self.assertEqual((code, res), (401, {"error": "We couldn't sign you in with Google. Try again."}))

    def test_bad_tokens_are_refused_with_one_generic_message(self):
        other = id_tokens.new_key()
        cases = {
            "bad signature": dict(key=other),
            "unknown key id": dict(key={**other, "kid": "missing"}),
            "wrong issuer": dict(iss="https://accounts.google.com"),          # a real issuer is not accepted here
            "wrong audience": dict(aud="someone-else.example.test"),
            "expired": dict(iat=int(self.now.timestamp()) - 4000, exp=int(self.now.timestamp()) - 3000),
            "issued in the future": dict(iat=int(self.now.timestamp()) + 3600, exp=int(self.now.timestamp()) + 4000),
            "wrong nonce": dict(nonce="not-the-nonce-we-gave"),
            "no nonce": dict(nonce=None),
            "algorithm none": dict(header={"alg": "none"}),
            "embedded key": dict(header={"jwk": {"kty": "RSA"}}),
        }
        for label, change in cases.items():
            with self.subTest(label):
                attempt, token = self.forged(**change)
                self.refused(attempt, token)
        attempt = self.start()
        self.refused(attempt, "not.a.token")
        attempt, token = self.forged()
        h, c, s = token.split(".")
        claims = json.loads(id_tokens.unb64url(c))
        claims["sub"] = "000someone-else"                                       # edited claims break the signature
        self.refused(attempt, h + "." + id_tokens.b64url(json.dumps(claims).encode()) + "." + s)

    def test_tokens_and_states_work_once(self):
        attempt = self.start()
        token = self.provider_page(attempt)["id_token"]
        self.assertEqual(self.exchange(attempt, token, terms_version=TERMS)[0], 201)
        self.refused(attempt, token)                                         # same state again
        second = self.start()
        code, _ = self.exchange(second, token, terms_version=TERMS)          # same token, new state: nonce differs
        self.assertEqual(code, 401)

    def test_state_expires_and_is_bound_to_provider_and_purpose(self):
        attempt = self.start()
        page = self.provider_page(attempt)
        self.now += timedelta(minutes=11)
        self.refused(attempt, page["id_token"])
        link = self.start(purpose="LINK")
        self.refused(link, self.provider_page(link)["id_token"])            # a link attempt can't sign in

    def test_previous_key_still_verifies_after_rotation(self):
        attempt = self.start()
        token = self.provider_page(attempt)["id_token"]
        ps.rotate_synthetic_key("google")
        self.assertEqual(self.exchange(attempt, token, terms_version=TERMS)[0], 201)
        retired = ps.synthetic_keys("google")[1]
        ps.rotate_synthetic_key("google")                                    # two rotations later the old key is gone
        attempt, token = self.forged(key=retired)
        self.refused(attempt, token)

    def test_a_passenger_token_never_gives_driver_or_staff_access(self):
        attempt = self.start()
        page = self.provider_page(attempt)
        self.bad(400, lambda: self.exchange(attempt, page["id_token"], terms_version=TERMS, role="driver"))
        code, res = self.sign_in()
        who = self.as_user(res)
        self.assertEqual(res["account"]["role"], "passenger")
        self.bad(404, lambda: self.get(who, "/admin/verifications"))
        self.bad(404, lambda: self.get(who, "/invitations"))

    def test_too_many_failures_are_rate_limited(self):
        for _ in range(ps.FAILURE_LIMIT):
            attempt, token = self.forged(aud="wrong.example.test")
            self.refused(attempt, token)
        attempt = self.start()
        code, res = self.exchange(attempt, self.provider_page(attempt)["id_token"], terms_version=TERMS)
        self.assertEqual(code, 429)

    def test_nothing_secret_is_kept(self):
        attempt = self.start()
        token = self.provider_page(attempt)["id_token"]
        self.exchange(attempt, token, terms_version=TERMS)
        stored = self.path.read_bytes().decode("latin-1")                    # everything the pilot database holds
        self.assertIn("synthetic-google.rideguru.test", stored)             # the identity link is there
        self.assertNotIn(token, stored)
        self.assertNotIn(token.split(".")[2], stored)
        self.assertNotIn("test.rider.one@example.test", stored)
        self.assertNotIn(attempt["nonce"], stored)

    # ---------- linking ----------
    def link(self, who, provider="apple", person="test-rider-1"):
        attempt = self.start(provider, "LINK")
        page = self.provider_page(attempt, person)
        return self.result(who, "POST", "/auth/provider/link", {"provider": provider, "state": attempt["state"],
                                                                "id_token": page["id_token"]})

    def test_link_unlink_and_the_last_method_stays(self):
        code, res = self.sign_in("google")
        who = self.as_user(res)
        code, methods = self.link(who, "apple")
        self.assertEqual(code, 200)
        self.assertEqual([p["provider"] for p in methods["providers"]], ["google", "apple"])
        code, apple = self.sign_in("apple")                                   # Apple now reaches the same account
        self.assertEqual((code, apple["account"]["id"]), (200, res["account"]["id"]))
        self.post(who, "/auth/provider/unlink", {"provider": "apple"})
        self.bad(409, lambda: self.post(who, "/auth/provider/unlink", {"provider": "google"}))   # last way in

    def test_link_needs_a_fresh_sign_in_and_cannot_steal_an_identity(self):
        code, a = self.sign_in("google", "test-rider-1")
        code, b = self.sign_in("google", "test-rider-2")
        self.tokens["a"], self.tokens["b"] = a["token"], b["token"]
        code, res = self.result("b", "POST", "/auth/provider/link", {"provider": "google", "state": "x", "id_token": "y"})
        self.assertEqual(code, 401)                                           # bad state: refused before anything
        attempt = self.start("google", "LINK")
        page = self.provider_page(attempt, "test-rider-1")                   # rider one's Google
        code, res = self.result("b", "POST", "/auth/provider/link", {"provider": "google", "state": attempt["state"],
                                                                     "id_token": page["id_token"]})
        self.assertEqual(code, 409)
        self.now += timedelta(minutes=11)
        self.bad(403, lambda: self.link("a", "apple"))
        self.bad(403, lambda: self.post("a", "/auth/provider/unlink", {"provider": "google"}))
        self.bad(401, lambda: self.post(None, "/auth/provider/unlink", {"provider": "google"}))

    def test_password_account_can_add_google_and_drivers_cannot(self):
        code, methods = self.link("rider-test", "google")
        self.assertEqual((code, methods["password"]), (200, True))
        self.post("rider-test", "/auth/provider/unlink", {"provider": "google"})   # password still there
        self.bad(403, lambda: self.link("driver-test", "google"))

    def test_sign_out_ends_the_session(self):
        code, res = self.sign_in()
        who = self.as_user(res)
        self.post(who, "/auth/logout", {})
        self.bad(401, lambda: self.get(who, "/auth/me"))

    def test_off_switch(self):
        with patch.object(PilotMarket, "PROVIDER_MODE", "OFF"):
            self.assertEqual({p["available"] for p in self.get(None, "/auth/providers")["providers"]}, {False})
            self.bad(503, lambda: self.start())


for _name in [n for n in dir(_base.PilotTests) if n.startswith("test_")]:
    setattr(ProviderSignInTests, _name, None)   # those run in test_community_pilot

if __name__ == "__main__":
    unittest.main()
