<!-- SPDX-License-Identifier: AGPL-3.0-only -->
# RideGuru app API contract

`app-openapi.json` is the contract between the rider and driver apps and the
backend. It lists the 43 calls the apps make, the fields they send, the main
fields they read back, who makes each call and which local server serves it.

It exists so the backend can be rebuilt (PostgreSQL, PostGIS, real routing,
managed identity and payments) without breaking the apps, and so the native
apps can generate a typed client instead of copying paths by hand.

## Rules

- The file is generated. Edit `scripts/build_app_openapi.py`, then run
  `python scripts/build_app_openapi.py`.
- `tests/test_app_contract.py` fails when the app, the contract or a server
  disagree:
  - every `api(...)` call in `web/app.html` must be in the contract, with only
    declared fields, every required field and a retry key wherever the
    contract asks for `request_id`;
  - every contract operation must be used by the app (or be listed as not yet
    used, like `GET /auth/me`, which the native apps need to restore a session);
  - the demo server (`community_local.py`) and the signed-in server
    (`pilot_local.py`) must route exactly the operations marked for them in
    `x-modes`, for each role in `x-roles`.
- Changing an existing operation in a breaking way (removing it, renaming a
  field, making a field required) needs a new version of the operation and a
  note in the pull request. Adding optional fields is fine.

## Conventions

- Errors are `{"error": "plain-language message"}` with a 4xx or 5xx status.
- Writes that carry `request_id` are safe to retry with the same key. The
  same key with different fields is refused with 409.
- `expected_version` is the version you last saw. A stale one is refused with
  409; reload and try again.
- Demo mode identifies the caller with the `X-Demo-Actor` header. Signed-in
  mode uses `Authorization: Bearer <token>` from `POST /auth/login`.
- Synthetic test data only. The contract has no field for real names, phone
  numbers, addresses or payment details.

## Using it

Generate a TypeScript client for a React Native app, for example:

```sh
npx openapi-typescript docs/api/app-openapi.json -o app/src/api/schema.d.ts
```

Reviewer and operations endpoints (approvals, finance desk, recovery desk)
are intentionally out of scope; they belong to the reviewer console.
