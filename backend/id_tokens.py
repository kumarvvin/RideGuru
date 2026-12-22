# SPDX-License-Identifier: AGPL-3.0-only
"""Check provider ID tokens (RS256 JWTs) with the standard library only.

What a real Google or Apple sign-in needs from the server, per their documentation:
- the signature, with RS256 only and a key the provider publishes (matched by `kid`);
- `iss` is the provider's issuer and `aud` is our own client ID;
- `exp` has not passed and `iat` is not in the future (small clock allowance);
- `nonce` matches the one this server gave the sign-in attempt.
Anything else fails closed. Claims the app sends alongside the token are never trusted.

This module also signs tokens for the synthetic test providers (see provider_sign_in.py):
the keys are made fresh in memory each time the server starts and are never written down.
"""
import base64
import hashlib
import json
import secrets
import time
from hmac import compare_digest

SKEW_SECONDS = 60
MAX_TOKEN_BYTES = 8192
# DER prefix of a SHA-256 DigestInfo (RFC 8017, section 9.2)
SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


class TokenError(Exception):
    """Why a token was refused. Logged as a short code; never shown with the token."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64url(text):
    if not isinstance(text, str) or not text or len(text) > MAX_TOKEN_BYTES:
        raise TokenError("MALFORMED")
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (ValueError, TypeError):
        raise TokenError("MALFORMED") from None


def _int(b):
    return int.from_bytes(b, "big")


def _emsa(digest, size):
    pad = size - len(SHA256_PREFIX) - len(digest) - 3
    if pad < 8:
        raise TokenError("KEY_TOO_SMALL")
    return b"\x00\x01" + b"\xff" * pad + b"\x00" + SHA256_PREFIX + digest


def rsa_verify(n, e, message, signature):
    size = (n.bit_length() + 7) // 8
    if len(signature) != size or n.bit_length() < 2048:
        return False
    s = _int(signature)
    if s >= n:
        return False
    em = pow(s, e, n).to_bytes(size, "big")
    return compare_digest(em, _emsa(hashlib.sha256(message).digest(), size))


# ---------- synthetic keys (test providers only) ----------
_SMALL_PRIMES = [p for p in range(3, 2000, 2) if all(p % q for q in range(3, int(p ** 0.5) + 1, 2))]


def _probable_prime(n, rounds=40):
    if any(n % p == 0 for p in _SMALL_PRIMES):
        return n in _SMALL_PRIMES
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for _ in range(rounds):
        x = pow(secrets.randbelow(n - 3) + 2, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _prime(bits):
    while True:
        c = secrets.randbits(bits) | (1 << (bits - 1)) | (1 << (bits - 2)) | 1
        if _probable_prime(c):
            return c


def new_key(bits=2048, e=65537):
    """An RSA key for a synthetic provider. Kept in memory only."""
    while True:
        p, q = _prime(bits // 2), _prime(bits // 2)
        phi = (p - 1) * (q - 1)
        if p != q and phi % e and (p * q).bit_length() == bits:
            return {"kid": "synthetic-" + secrets.token_hex(6), "n": p * q, "e": e, "d": pow(e, -1, phi)}


def public_jwk(key):
    size = (key["n"].bit_length() + 7) // 8
    return {"kty": "RSA", "alg": "RS256", "use": "sig", "kid": key["kid"],
            "n": b64url(key["n"].to_bytes(size, "big")), "e": b64url(key["e"].to_bytes(3, "big").lstrip(b"\x00"))}


def sign(key, claims, header=None):
    head = {"alg": "RS256", "kid": key["kid"], "typ": "JWT", **(header or {})}
    signing_input = (b64url(json.dumps(head, separators=(",", ":")).encode()) + "." +
                     b64url(json.dumps(claims, separators=(",", ":")).encode())).encode()
    size = (key["n"].bit_length() + 7) // 8
    sig = pow(_int(_emsa(hashlib.sha256(signing_input).digest(), size)), key["d"], key["n"]).to_bytes(size, "big")
    return signing_input.decode() + "." + b64url(sig)


# ---------- verification ----------
def verify(token, jwks, issuers, audience, nonce, now=None):
    """Return the claims of a valid token, or raise TokenError."""
    if not isinstance(token, str) or len(token) > MAX_TOKEN_BYTES or token.count(".") != 2:
        raise TokenError("MALFORMED")
    h64, c64, s64 = token.split(".")
    try:
        header = json.loads(unb64url(h64))
        claims = json.loads(unb64url(c64))
    except ValueError:
        raise TokenError("MALFORMED") from None
    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise TokenError("MALFORMED")
    if header.get("alg") != "RS256":                       # never "none", HS256 or anything else
        raise TokenError("ALGORITHM")
    if set(header) - {"alg", "kid", "typ"}:                # no embedded keys (jwk, jku, x5u ...)
        raise TokenError("HEADER")
    key = next((k for k in jwks if k.get("kid") == header.get("kid") and k.get("kty") == "RSA"
                and k.get("alg", "RS256") == "RS256" and k.get("use", "sig") == "sig"), None)
    if key is None:
        raise TokenError("UNKNOWN_KEY")
    if not rsa_verify(_int(unb64url(key["n"])), _int(unb64url(key["e"])), (h64 + "." + c64).encode(), unb64url(s64)):
        raise TokenError("SIGNATURE")
    now = time.time() if now is None else now
    if claims.get("iss") not in issuers:
        raise TokenError("ISSUER")
    aud = claims.get("aud")
    if not (aud == audience or (isinstance(aud, list) and audience in aud and claims.get("azp") == audience)):
        raise TokenError("AUDIENCE")
    exp, iat = claims.get("exp"), claims.get("iat")
    if not isinstance(exp, int) or not isinstance(iat, int) or isinstance(exp, bool) or isinstance(iat, bool):
        raise TokenError("TIMES")
    if exp <= now - SKEW_SECONDS:
        raise TokenError("EXPIRED")
    if iat > now + SKEW_SECONDS or exp - iat > 24 * 3600:
        raise TokenError("TIMES")
    sub = claims.get("sub")
    if not isinstance(sub, str) or not 1 <= len(sub) <= 255:
        raise TokenError("SUBJECT")
    if not isinstance(claims.get("nonce"), str) or not compare_digest(claims["nonce"].encode(), nonce.encode()):
        raise TokenError("NONCE")
    return claims
