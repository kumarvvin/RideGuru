# SPDX-License-Identifier: AGPL-3.0-only
"""Authenticated ingress for protected synthetic staging behind Railway's edge (#253).

Railway does not publish its edge peer addresses, and peers on the private network reach the app
without the edge's header cleanup. So no decision here depends on the client address or on any
forwarded header: every request except /health and the gate page itself must carry a gate cookie
that only a holder of the owner-shared access code can obtain.

Cookie: ``v1.<expiry>.<nonce>.<mac>``, mac = HMAC-SHA256(key, "v1|<host>|<expiry>|<nonce>"), with
key = HMAC-SHA256(access code, "rideguru-staging-gate-v1"). Bound to the exact host, valid at most
12 hours, and revoked for everyone by rotating the access code. Standard library only.
"""
import hashlib
import hmac
import re
import secrets
import time

COOKIE = "__Host-rg_gate"
LIFETIME_S = 12 * 3600
SKEW_S = 60
CODE_MIN, CODE_MAX, CODE_DISTINCT = 32, 128, 16
_CODE = re.compile(r"[\x21-\x7e]+")          # printable ASCII, no spaces
_VALUE = re.compile(r"v1\.([0-9]{10})\.([0-9a-f]{32})\.([0-9a-f]{64})")
_LABEL = b"rideguru-staging-gate-v1"


def code(value):
    """The access code, or ValueError. High entropy is the owner's job (a generated code); this
    refuses the obviously weak: short, spaced, non-ASCII or low-variety values."""
    if (not isinstance(value, str) or not CODE_MIN <= len(value) <= CODE_MAX or not _CODE.fullmatch(value)
            or len(set(value)) < CODE_DISTINCT):
        raise ValueError("weak or malformed access code")
    return value


def key(access_code):
    return hmac.new(access_code.encode(), _LABEL, hashlib.sha256).digest()


def accepts(gate_key, submitted):
    """Constant-time check of a submitted code against the configured key."""
    if not isinstance(submitted, str) or not 1 <= len(submitted) <= CODE_MAX:
        return False
    return hmac.compare_digest(key(submitted), gate_key)


def _mac(gate_key, host, expiry, nonce):
    return hmac.new(gate_key, f"v1|{host}|{expiry}|{nonce}".encode(), hashlib.sha256).hexdigest()


def mint(gate_key, host, now=None):
    expiry = int(now if now is not None else time.time()) + LIFETIME_S
    nonce = secrets.token_hex(16)
    return f"v1.{expiry}.{nonce}.{_mac(gate_key, host, expiry, nonce)}"


def valid(gate_key, host, value, now=None):
    if not gate_key or not isinstance(value, str):
        return False
    m = _VALUE.fullmatch(value)
    if not m:
        return False
    now = int(now if now is not None else time.time())
    expiry = int(m.group(1))
    if not now < expiry <= now + LIFETIME_S + SKEW_S:
        return False
    return hmac.compare_digest(_mac(gate_key, host, expiry, m.group(2)), m.group(3))


def set_cookie(value):
    return f"{COOKIE}={value}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age={LIFETIME_S}"
