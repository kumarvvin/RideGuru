# Passenger sign-in: Google, Apple, phone and password (#126)

Status: **synthetic only.** In the signed-in pilot (`pilot_local.py`), "Continue with Google" and
"Continue with Apple" use test providers that run inside RideGuru's own server. No request
reaches Google or Apple, and no real account is used. Real provider sign-in stays off until the
owner separately approves the client IDs, the privacy and security review, and testing on real
devices.

## How it works

1. `POST /auth/provider/start {provider, purpose}`: the server creates a single-use `state` and
   `nonce`, valid for 10 minutes. The state is stored only as a digest. The nonce is kept until the
   attempt is used or expires.
2. The app opens the provider with the nonce. Here, `POST /auth/provider/synthetic` stands in for
   the provider's page: a test person allows or cancels.
   - If they allow, the test provider signs an RS256 ID token with a key created in memory when the
     server starts.
   - Test issuers are `https://synthetic-google.rideguru.test` and
     `https://synthetic-apple.rideguru.test`, so a test token can never pass as a real one.
   - Like Apple, the Apple test provider puts the SHA-256 of the nonce in the token. It gives a
     private relay address and passes the name only on the first authorization.
3. `POST /auth/provider/exchange {provider, state, id_token, name?, terms_version?}`: the server
   checks the token itself (`backend/id_tokens.py`):
   - RS256 only; `none`, HS256 and embedded keys (`jwk`, `jku`, `x5u`) are refused;
   - the key must be one the provider publishes, matched by `kid`;
   - the signature, `iss`, `aud` (our client ID), `exp` and `iat` (60 s clock allowance, at most a
     24 h lifetime), `sub`, and the nonce;
   - the state must match the provider and the purpose.

   Each token is accepted once: its SHA-256 is kept until it expires.

   The first sign-in creates one **passenger** account and records the terms version and time.
   Later sign-ins reach the same account through the unique `(issuer, subject)` link.
   - Accounts are **never linked by email**, including Apple relay addresses.
   - The app cannot choose a role. Extra fields such as `role` are refused, and provider sign-in
     never gives driver or staff access.

Signed in:
- `GET /auth/methods` lists the ways the account can sign in.
- `POST /auth/provider/link` and `/unlink` add or remove a provider. Both need a sign-in from the
  last 10 minutes and are for passengers only. Removing the last way in is refused.
- `POST /auth/profile` changes the name drivers see.

## Threat model (what is defended, and how)

| Threat | Defence |
|---|---|
| Forged or edited token | RS256 signature checked against the provider's published keys; edited claims break the signature |
| Algorithm confusion (`none`, HS256 with the public key, embedded `jwk`) | Only `RS256`; header may hold only `alg`, `kid`, `typ` |
| Token made for another app | `aud` must equal our client ID (`azp` checked when `aud` is a list) |
| Token from another issuer, or a real token in test mode | Only the configured issuer; test and real issuers never overlap |
| Stolen or replayed token | The nonce is bound to a single-use server state (10 min); the token digest is remembered until it expires |
| Login CSRF / mix-up | The state is bound to the provider and the purpose (sign in or link) and is used up on every try |
| Key rotation | Keys matched by `kid`; the previous key keeps working until the next rotation; unknown `kid` fails closed |
| Account takeover through email | No email matching anywhere; links are only by `(issuer, subject)`; linking needs a signed-in, recent session |
| Taking another person's identity when linking | 409 if that provider account already signs in to another RideGuru account |
| Locking yourself out | The last way in can't be removed |
| Role escalation | New accounts are always passengers; role isn't an input; linking only for passengers |
| Enumeration | Every token failure gives the same message; nothing says whether an account exists |
| Guessing / flooding | 50 failed checks per provider per 15 minutes across everyone; at most 200 sign-ins in progress |
| Secrets in storage or logs | Raw tokens, nonces and emails are never stored; only a masked hint (`t•••@example.test`) and digests. Events record a reason code only |
| Duplicate accounts from double taps or races | Each request runs in one database transaction; the `(issuer, subject)` key is unique |

## Not done yet (later parts of #126)

- **Web session storage.** The web app keeps the bearer token in `sessionStorage`. The issue asks
  for an HTTP-only cookie with CSRF protection. That changes every web call, so it is a separate
  step.
- **Phone session storage.** Phones start signed out after a restart. Staying signed in needs the
  platform's secure storage (`expo-secure-store`), a new dependency to review.
- **Account recovery and deletion.** These are coordinated with #89 before any live sign-up.
- **Production database.** A schema and migration for `identities` that works with #31 (Postgres)
  is still to come. Here the links live in the pilot's SQLite state (`_identities`).

## Turning on real Google or Apple (owner approval needed; not done here)

Needs:
- a Google OAuth client ID for each platform;
- an Apple Services ID or bundle ID with Sign in with Apple enabled;
- server-side configuration (never in the phone build);
- fetching and caching the providers' published keys:
  - Google: `https://www.googleapis.com/oauth2/v3/certs`, issuer `https://accounts.google.com`
    or `accounts.google.com`;
  - Apple: `https://appleid.apple.com/auth/keys`, issuer `https://appleid.apple.com`;
- the native sign-in SDKs, with test devices signed in to test accounts.

`id_tokens.verify` already takes the issuer list, audience and key set, so the real providers
would plug in there. References:
- https://developers.google.com/identity/gsi/web/guides/verify-google-id-token
- https://developer.apple.com/documentation/signinwithapple

## Switches

- `RIDEGURU_PILOT_PROVIDERS=off` hides the test providers. The buttons then say the sign-in isn't
  available, and every provider endpoint answers 503.
- Phone codes and password sign-in work as before.
