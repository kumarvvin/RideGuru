# SPDX-License-Identifier: AGPL-3.0-only
"""Continue with Google / Continue with Apple for passengers (#126), signed-in pilot only.

Flow (the same shape as the real providers):
1. POST /auth/provider/start: the server makes a single-use `state` and `nonce` (10 minutes).
2. The app opens the provider, passing the nonce, and gets back a signed ID token.
   Here that provider is SYNTHETIC: POST /auth/provider/synthetic stands in for the
   provider's own page and signs with keys made in memory at start-up. Its issuers are
   `https://synthetic-*.rideguru.test`, so a test token can never pass as a real one.
3. POST /auth/provider/exchange: the server checks the token itself (id_tokens.verify:
   signature, RS256 only, issuer, our client ID, expiry, nonce; each token is accepted once)
   and signs the person in. The first sign-in creates one passenger account; later sign-ins
   reach the same account through the (issuer, subject) link, never through email.

Real Google and Apple sign-in stay off: they need client IDs, Apple Sign in with Apple setup,
published-key fetching and the owner's approval (docs/PASSENGER_SIGN_IN.md). Raw tokens are never
stored or logged; only their SHA-256 digest is kept until they expire, to refuse replays.
"""
from datetime import timedelta
from hashlib import sha256
from secrets import token_hex, token_urlsafe
import re

from .app import Problem, dt
from .community_market import fields, get_enum, new_id
from . import id_tokens, pilot_accounts as accounts

TERMS_VERSION = "rideguru-pilot-terms-2026-12"
ATTEMPT_TTL = timedelta(minutes=10)
FRESH_SESSION = timedelta(minutes=10)
MAX_ATTEMPTS = 200
NAME_MAX = 60
FAILURE_LIMIT = 50          # failed token checks per provider per 15 minutes, across everyone
FAILURE_WINDOW = timedelta(minutes=15)

PROVIDERS = {
    "google": {"label": "Google", "synthetic_issuer": "https://synthetic-google.rideguru.test",
               "client_id": "rideguru-pilot-web.synthetic-google.test", "hashed_nonce": False},
    "apple": {"label": "Apple", "synthetic_issuer": "https://synthetic-apple.rideguru.test",
              "client_id": "test.rideguru.pilot", "hashed_nonce": True},   # Apple puts SHA-256(nonce) in the token
}
# Test people on the synthetic provider pages. No real names or addresses.
TEST_PEOPLE = {
    "test-rider-1": {"name": "Test Rider One", "email": "test.rider.one@example.test"},
    "test-rider-2": {"name": "Test Rider Two", "email": "test.rider.two@example.test"},
    "test-rider-3": {"name": "Test Rider Three", "email": "test.rider.three@example.test"},
}

_KEYS = {}   # provider -> [current key, previous key]; in memory only, new at each start


def synthetic_keys(provider):
    if provider not in _KEYS:
        _KEYS[provider] = [id_tokens.new_key()]
    return _KEYS[provider]


def rotate_synthetic_key(provider):
    """New signing key; the previous one still verifies until the next rotation."""
    _KEYS[provider] = [id_tokens.new_key(), *synthetic_keys(provider)[:1]]


def _digest(text):
    return sha256(text.encode()).hexdigest()


def email_hint(email):
    if not isinstance(email, str) or "@" not in email:
        return None
    local, domain = email.split("@", 1)
    return local[:1] + "•••@" + domain


class ProviderSignIn:
    """Mixed into PilotMarket. Uses _accounts, _sessions, _login_guard, _identities,
    _provider_attempts, _used_tokens and _synthetic_grants."""

    PROVIDER_MODE = "SYNTHETIC"   # or "OFF"; real providers are not wired in this phase

    # ---------- what the app may offer ----------
    def providers(self):
        on = self.PROVIDER_MODE == "SYNTHETIC"
        return {"providers": [{"provider": p, "label": c["label"], "available": on,
                               "mode": "SYNTHETIC" if on else "OFF",
                               "note": ("Test sign-in: no real " + c["label"] + " account is used") if on
                               else c["label"] + " sign-in isn't available yet"} for p, c in PROVIDERS.items()],
                "terms_version": TERMS_VERSION, "synthetic": True}

    def _provider(self, value):
        provider = get_enum(value, tuple(PROVIDERS), "provider")
        if self.PROVIDER_MODE != "SYNTHETIC":
            raise Problem(503, PROVIDERS[provider]["label"] + " sign-in isn't available yet")
        return provider

    def _prune_provider_state(self, now):
        for k in [k for k, a in self._provider_attempts.items() if dt(a["expires_at"]) <= now]:
            del self._provider_attempts[k]
        stamp = now.timestamp()
        for k in [k for k, exp in self._used_tokens.items() if exp + id_tokens.SKEW_SECONDS < stamp]:
            del self._used_tokens[k]

    # ---------- 1. start ----------
    def provider_start(self, body):
        fields(body, ("provider", "purpose"))
        provider = self._provider(body["provider"])
        purpose = get_enum(body["purpose"], ("SIGN_IN", "LINK"), "purpose")
        now = self.clock()
        self._prune_provider_state(now)
        if len(self._provider_attempts) >= MAX_ATTEMPTS:
            return 429, {"error": "Too many sign-ins in progress. Try again in a few minutes."}
        state, nonce = token_urlsafe(24), token_urlsafe(24)
        self._provider_attempts[_digest(state)] = {"provider": provider, "purpose": purpose, "nonce": nonce,
                                                   "expires_at": (now + ATTEMPT_TTL).isoformat()}
        return 201, {"provider": provider, "state": state, "nonce": nonce,
                     "client_id": PROVIDERS[provider]["client_id"], "expires_at": (now + ATTEMPT_TTL).isoformat(),
                     "mode": "SYNTHETIC", "synthetic": True}

    # ---------- 2. the synthetic provider's own page ----------
    def provider_synthetic(self, body):
        fields(body, ("provider", "nonce", "test_user", "consent"))
        provider = self._provider(body["provider"])
        person = get_enum(body["test_user"], tuple(TEST_PEOPLE), "test_user")
        if body["consent"] is not True:
            return 200, {"outcome": "CANCELLED", "synthetic": True}
        nonce = body["nonce"]
        if not isinstance(nonce, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", nonce):
            raise Problem(400, "Missing sign-in nonce")
        c, now = PROVIDERS[provider], int(self.clock().timestamp())
        fixture = TEST_PEOPLE[person]
        claims = {"iss": c["synthetic_issuer"], "aud": c["client_id"], "sub": "000" + _digest(provider + person)[:18],
                  "iat": now, "exp": now + 600, "nonce": _digest(nonce) if c["hashed_nonce"] else nonce,
                  "email": fixture["email"], "email_verified": True}
        out = {"outcome": "AUTHORIZED", "synthetic": True}
        grant = provider + ":" + person
        if provider == "google":
            claims["name"] = fixture["name"]
        else:
            # Apple: a private relay address, and the name only on the first authorization, outside the token.
            claims["email"] = "relay-" + _digest(person)[:10] + "@privaterelay.appleid.test"
            claims["is_private_email"] = True
            if grant not in self._synthetic_grants:
                out["user"] = {"name": fixture["name"]}
        self._synthetic_grants[grant] = True
        out["id_token"] = id_tokens.sign(synthetic_keys(provider)[0], claims)
        return 200, out

    # ---------- 3. exchange ----------
    def _check_token(self, body, purpose):
        """The verified claims, or None. Uses up the state on every try."""
        now = self.clock()
        self._prune_provider_state(now)
        provider = self._provider(body["provider"])
        attempt = self._provider_attempts.pop(_digest(body["state"]) if isinstance(body["state"], str) else "", None)
        guard_key = "provider:" + provider
        row = self._login_guard.get(guard_key)
        if row and now >= dt(row["until"]):
            del self._login_guard[guard_key]
            row = None
        if row and row["count"] >= FAILURE_LIMIT:
            return provider, None, (429, {"error": "Too many sign-in attempts. Try again in 15 minutes."})
        refused = (401, {"error": f"We couldn't sign you in with {PROVIDERS[provider]['label']}. Try again."})

        def fail(code):
            self._login_guard.setdefault(guard_key, {"count": 0, "until": (now + FAILURE_WINDOW).isoformat()})["count"] += 1
            self._event("PROVIDER_SIGN_IN_REFUSED", provider, code)   # the reason code only, never the token
            return provider, None, refused

        if not attempt or attempt["provider"] != provider or attempt["purpose"] != purpose:
            return fail("STATE")
        c, token = PROVIDERS[provider], body["id_token"]
        expected = _digest(attempt["nonce"]) if c["hashed_nonce"] else attempt["nonce"]
        try:
            claims = id_tokens.verify(token, [id_tokens.public_jwk(k) for k in synthetic_keys(provider)],
                                      (c["synthetic_issuer"],), c["client_id"], expected, now.timestamp())
        except id_tokens.TokenError as e:
            return fail(e.code)
        used = _digest(token)
        if used in self._used_tokens:
            return fail("REPLAY")
        self._used_tokens[used] = claims["exp"]
        return provider, claims, None

    def _display_name(self, value):
        if value is None:
            return None
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= NAME_MAX or re.search(r"[\x00-\x1f<>]", value):
            raise Problem(400, f"Use a name of 1 to {NAME_MAX} characters")
        return value.strip()

    def provider_exchange(self, body):
        if not isinstance(body, dict) or not {"provider", "state", "id_token"} <= set(body) <= {"provider", "state", "id_token", "name", "terms_version"}:
            raise Problem(400, "Unexpected or missing input fields; expected: provider, state, id_token, optional name and terms_version")
        name = self._display_name(body.get("name"))
        provider, claims, refused = self._check_token(body, "SIGN_IN")
        if refused:
            return refused
        key = claims["iss"] + "|" + claims["sub"]
        link = self._identities.get(key)
        now = self.clock()
        if link and link["uid"] in self._accounts:
            account = self._accounts[link["uid"]]
            status, session = self._issue_session(account, now, "PROVIDER_LOGIN")
            return status, {**session, "new_account": False}
        if body.get("terms_version") != TERMS_VERSION:
            return 409, {"error": "Agree to the terms and privacy notice to create your account", "terms_version": TERMS_VERSION}
        if len(self._accounts) >= accounts.MAX_ACCOUNTS:
            raise Problem(409, "Local account capacity reached")
        uid = "rider-" + new_id()
        account = {"id": uid, "username": provider + "-" + token_hex(3), "role": "passenger",   # passenger only, whatever the app asks
                   "salt": token_hex(16), "password_hash": token_hex(32), "password_set": False,
                   "display_name": name or self._token_name(claims),
                   "terms": {"version": TERMS_VERSION, "accepted_at": now.isoformat()}, "created_via": provider}
        self._accounts[uid] = account
        self._identities[key] = self._identity_row(uid, provider, claims, now)
        self._event("LOCAL_ACCOUNT_CREATED", uid, uid)
        status, session = self._issue_session(account, now, "PROVIDER_LOGIN")
        return 201, {**session, "new_account": True}

    def _token_name(self, claims):
        try:
            return self._display_name(claims.get("name")) if isinstance(claims.get("name"), str) else None
        except Problem:
            return None

    def _identity_row(self, uid, provider, claims, now):
        return {"uid": uid, "provider": provider, "linked_at": now.isoformat(), "account_hint": email_hint(claims.get("email")),
                "private_relay": claims.get("is_private_email") in (True, "true"),
                # Provenance: the provider said the email was verified. Never treated as phone verification.
                "provider_verified_contact": claims.get("email_verified") in (True, "true")}

    # ---------- signed-in: methods, link, unlink, name ----------
    def _fresh(self, digest):
        row = self._sessions.get(digest)
        if not row or self.clock() - dt(row["created_at"]) > FRESH_SESSION:
            raise Problem(403, "For your security, sign in again, then try within 10 minutes")

    def _methods(self, account):
        password = account.get("password_set", "phone_digest" not in account)
        linked = sorted(({"provider": r["provider"], "account_hint": r["account_hint"], "private_relay": r["private_relay"],
                          "linked_at": r["linked_at"]} for r in self._identities.values() if r["uid"] == account["id"]),
                        key=lambda r: r["linked_at"])
        return {"password": bool(password), "text_code": "phone_digest" in account, "providers": linked}

    def sign_in_methods(self, account):
        m = self._methods(account)
        count = int(m["password"]) + int(m["text_code"]) + len(m["providers"])
        return {**m, "can_unlink": count > 1, "terms": account.get("terms"), "display_name": account.get("display_name"),
                "synthetic": True}

    def provider_link(self, account, digest, body):
        fields(body, ("provider", "state", "id_token"))
        if account["role"] != "passenger":
            raise Problem(403, "Only passenger accounts can add Google or Apple sign-in for now")
        self._fresh(digest)
        provider, claims, refused = self._check_token(body, "LINK")
        if refused:
            return refused
        key = claims["iss"] + "|" + claims["sub"]
        link = self._identities.get(key)
        if link and link["uid"] != account["id"] and link["uid"] in self._accounts:
            return 409, {"error": f"That {PROVIDERS[provider]['label']} account already signs in to another RideGuru account"}
        if any(r["uid"] == account["id"] and r["provider"] == provider and k != key for k, r in self._identities.items()):
            return 409, {"error": f"Remove the {PROVIDERS[provider]['label']} account you added before adding another"}
        if not link:
            self._identities[key] = self._identity_row(account["id"], provider, claims, self.clock())
            self._event("PROVIDER_LINKED", account["id"], account["id"])
        return 200, self.sign_in_methods(account)

    def provider_unlink(self, account, digest, body):
        fields(body, ("provider",))
        provider = get_enum(body["provider"], tuple(PROVIDERS), "provider")
        self._fresh(digest)
        keys = [k for k, r in self._identities.items() if r["uid"] == account["id"] and r["provider"] == provider]
        if not keys:
            raise Problem(404, f"{PROVIDERS[provider]['label']} isn't linked to this account")
        if not self.sign_in_methods(account)["can_unlink"]:
            raise Problem(409, "Add another way to sign in before removing your last one")
        for k in keys:
            del self._identities[k]
        self._event("PROVIDER_UNLINKED", account["id"], account["id"])
        return 200, self.sign_in_methods(account)

    def set_display_name(self, account, body):
        fields(body, ("name",))
        account["display_name"] = self._display_name(body["name"])
        if account["display_name"] is None:
            raise Problem(400, f"Use a name of 1 to {NAME_MAX} characters")
        return 200, self.sign_in_methods(account)
