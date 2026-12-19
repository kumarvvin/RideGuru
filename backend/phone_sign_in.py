# SPDX-License-Identifier: AGPL-3.0-only
"""Sign in with a phone number and a one-time code (sandbox).

Only fictional test numbers are accepted: any area code with 555-0100 to
555-0199, the range reserved for fiction. No SMS is sent: the sandbox returns
the code in the response so the app can show it. A real SMS provider would
replace `deliver()` and stop returning the code.

Stored: a SHA-256 digest of the number (never the number), a salted digest of
the code, expiry and attempt count. Codes last 5 minutes and allow 5 tries;
each number may ask for or fail a code 5 times per 15 minutes.
"""
from datetime import timedelta
from hashlib import sha256
from hmac import compare_digest
from secrets import randbelow, token_hex
import re

from .app import Problem, dt
from .community_market import fields, get_enum, new_id
from . import pilot_accounts as accounts

CODE_TTL = timedelta(minutes=5)
MAX_ATTEMPTS = 5
MAX_CHALLENGES = 200
POLICY = "rideguru-phone-sandbox-v1"


def normalize(value):
    """A US test number in E.164 form, or 400."""
    if not isinstance(value, str) or len(value) > 32 or not re.fullmatch(r"[\d\s()+.-]+", value):
        raise Problem(400, "Enter a US phone number")
    digits = re.sub(r"\D", "", value)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if not re.fullmatch(r"[2-9]\d{2}55501\d{2}", digits):
        raise Problem(400, "Use a test number: any area code with 555-0100 to 555-0199")
    return "+1" + digits


def number_digest(e164):
    return sha256(("rideguru-phone:" + e164).encode()).hexdigest()


def code_digest(code, salt):
    return sha256((salt + ":" + code).encode()).hexdigest()


def count_try(guard, key, now):
    """Per-number budget only; unlike password logins this never touches the global budget."""
    row = guard.setdefault(key, {"count": 0, "until": (now + accounts.LOGIN_WINDOW).isoformat()})
    row["count"] += 1


def hint(e164):
    return "•••-" + e164[-4:]


class PhoneSignIn:
    """Mixed into PilotMarket. Uses _phone_codes, _accounts, _sessions and _login_guard."""

    def _phone_account(self, digest):
        return next((a for a in self._accounts.values() if a.get("phone_digest") == digest), None)

    def _prune_codes(self, now):
        for cid in list(self._phone_codes):
            if dt(self._phone_codes[cid]["expires_at"]) <= now:
                del self._phone_codes[cid]

    def phone_start(self, body):
        fields(body, ("phone",))
        e164 = normalize(body["phone"])
        digest, now = number_digest(e164), self.clock()
        guard_key = "phone:" + digest[:32]
        if not accounts.login_budget(self._login_guard, guard_key, now):
            return 429, {"error": "Too many codes for this number. Try again in 15 minutes."}
        self._prune_codes(now)
        # One live code per number: a new request replaces the old one.
        for cid in [c for c, row in self._phone_codes.items() if row["phone_digest"] == digest]:
            del self._phone_codes[cid]
        if len(self._phone_codes) >= MAX_CHALLENGES:
            raise Problem(409, "Local sign-in capacity reached")
        count_try(self._login_guard, guard_key, now)
        code = f"{randbelow(10**6):06d}"
        salt = token_hex(8)
        cid = new_id()
        self._phone_codes[cid] = {"phone_digest": digest, "salt": salt, "code_digest": code_digest(code, salt),
                                  "hint": hint(e164), "attempts": 0, "created_at": now.isoformat(),
                                  "expires_at": (now + CODE_TTL).isoformat()}
        self._event("TEST_PHONE_CODE_ISSUED", cid, "phone-sandbox")
        return 201, {"challenge_id": cid, "phone_hint": hint(e164), "expires_at": self._phone_codes[cid]["expires_at"],
                     "new_account": self._phone_account(digest) is None, "delivery": "SANDBOX",
                     "sandbox_code": code, "policy_version": POLICY, "synthetic": True}

    def phone_verify(self, body):
        fields(body, ("challenge_id", "code", "role"))
        role = get_enum(body["role"], ("passenger", "driver"), "role")
        cid, code, now = body["challenge_id"], body["code"], self.clock()
        if not isinstance(cid, str) or not isinstance(code, str) or not re.fullmatch(r"\d{6}", code):
            raise Problem(400, "Enter the 6-digit code")
        self._prune_codes(now)
        row = self._phone_codes.get(cid)
        if not row:
            return 401, {"error": "That code expired. Ask for a new one."}
        if not compare_digest(code_digest(code, row["salt"]), row["code_digest"]):
            row["attempts"] += 1
            count_try(self._login_guard, "phone:" + row["phone_digest"][:32], now)
            if row["attempts"] >= MAX_ATTEMPTS:
                del self._phone_codes[cid]
                return 401, {"error": "Too many wrong codes. Ask for a new one."}
            return 401, {"error": "That code isn't right. Check it and try again."}
        del self._phone_codes[cid]
        self._login_guard.pop("phone:" + row["phone_digest"][:32], None)
        account = self._phone_account(row["phone_digest"])
        created = account is None
        if created:
            if len(self._accounts) >= accounts.MAX_ACCOUNTS:
                raise Problem(409, "Local account capacity reached")
            uid = ("rider" if role == "passenger" else "driver") + "-" + new_id()
            # No password: this account signs in with its phone only.
            name = "phone-" + row["hint"][-4:] + "-" + token_hex(2)
            account = {"id": uid, "username": name, "role": role, "phone_digest": row["phone_digest"],
                       "phone_hint": row["hint"], "salt": token_hex(16), "password_hash": token_hex(32)}
            self._accounts[uid] = account
            self._event("LOCAL_ACCOUNT_CREATED", uid, uid)
        status, session = self._issue_session(account, now, "LOCAL_PHONE_LOGIN")
        return status, {**session, "new_account": created}
