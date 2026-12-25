# V1 integrated browser acceptance (#215)

`tests/e2e_pg_v1_acceptance.py` runs one ride across the three apps on **one** protected runtime. It
uses real PostgreSQL 16, Redis 7 and Chromium, at desktop width and at 390px. Each role gets its own
browser context and signs in with its own account. Every step is a click in that role's own page.
There is no mocked API, no intercepted response, no direct SQL write and no test clock.

| Step | Passenger `/app` | Driver `/driver` | Staff `/admin` (lead) |
|---|---|---|---|
| 1 | Request IAH → Katy, in 1 minute | | |
| 2 | Find drivers | Go online at IAH, offer $76.00 | |
| 3 | Choose the offer, reserve (synthetic authorization) | | |
| 4 | See the booked vehicle, tap "coming out" | Confirm the vehicle, see readiness | |
| 5 | Issue the PIN | Arrive, enter the PIN, start at the booked time, complete | |
| 6 | Persisted receipt, CAPTURED_TEST | "You earned $76.00" | |
| 7 | | | Ride is completed, fare shown in detail, captured total in Finance |
| 8 | The server refuses driver actions | The server refuses passenger actions | The server refuses a driver command |

The test also checks that:
- no request leaves the runtime's origin
- the pages throw no errors
- nothing is kept in browser storage
- there is no horizontal overflow
- in the database, each of the two rides has exactly one completion, and the capture journal balances

## Run locally
```
RIDEGURU_TEST_PG_DSN=postgresql://rideguru_test:<local password>@127.0.0.1:5432/rideguru_test \
RIDEGURU_REQUIRE_PG_TESTS=1 RIDEGURU_REQUIRE_REDIS_TESTS=1 RIDEGURU_TEST_REDIS_BIN=/usr/bin/redis-server \
python3 -m unittest discover -s tests -p e2e_pg_v1_acceptance.py
```
- `RIDEGURU_E2E_SHOTS=<dir>` saves the 12 screenshots.
- `RIDEGURU_TEST_CHROMIUM_BIN` sets the browser.
- A run takes about 2 minutes, because each size waits for its booked start.

## Making it mandatory in CI
This needs an edit to `.github/workflows/ci.yml`, which assistants may not make; it is an owner
decision. Add the browser install step from draft #220, then one required step in the
real-service job, the same way #220 adds the passenger and driver steps:

```
python -m unittest discover -s tests -p "e2e_pg_*.py" -v
```

That runs all the PostgreSQL browser suites:
- driver
- staff console
- garage
- statement
- return advisor
- this V1 test

Fail the step unless the report ends in `OK` with no skips.
