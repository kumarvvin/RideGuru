# Driver app on the protected PostgreSQL/Redis runtime (#210)

`web/driver-pg.html` is the driver app for Codex's protected PostgreSQL + Redis core-test runtime (#202). It is served at `/driver` by that runtime's HTTP adapter, on the same origin, with the same cookie session, CSRF bearer marker, Host/Origin checks and positive action allowlist as Codex's workbench at `/`. It calls only actions in the runtime's `_FIELDS` allowlist, and a test enforces that. There is no second database, no SQLite route and no invented endpoint. Synthetic test accounts only (`driver_one`, `driver_two`).

The existing SQLite driver app (`web/app.html`), including My business, is unchanged.

## Journeys and the actions behind them

| Journey | What the driver does | Runtime actions |
|---|---|---|
| 1. Sign in, vehicle, availability | Signs in (passenger accounts are refused); current offers and booked rides are restored from the server; sees the verified ready vehicle; goes online at a test area, goes offline | `login`, `driver_current_rides`, `driver_vehicles`, `enable` + `publish_catalog`, `revoke`, `logout` |
| 2. Invitations and offers | Refreshes requests, enters a fare and sends an offer | `driver_invitations`, `offer` |
| 3. Assigned ride | Sees the passenger's booking and their own fare, confirms the vehicle | `driver_ride`, `assign` |
| 4. Pickup to drop-off | Marks arrived, enters the passenger's PIN (a wrong PIN is refused and counted), starts, completes; retries an unconfirmed test payment with the same command | `arrive`, `start_ride`, `complete_ride`; `release` / `release_assignment` before start |
| 5. Navigation, history and earnings | Opens Google or Apple Maps to the pickup area. Sees vehicle and driver verification status, the upcoming schedule, and closed-trip history with payment state and captured test gross, paged | external link (no server call), `driver_dashboard` (#221), `completion_status` |

Each write sends one idempotency key per distinct command. A retry after a network error replays the stored result and never books twice; the test retries an offer with the same key and checks there is one offer row.

What the page does not keep or assume:
- **Recovery.** At every sign-in, `driver_current_rides` restores held rides first, then unexpired offers, each with this driver's own fare. The page keeps no browser storage.
- **Online status.** The badge turns Offline when the 60-second lease ends, without a server read. After sign-in it says Unknown: the contract has no lease read.
- **Ride switch.** Opening a ride clears the previous fare and actions first. A failed read leaves nothing from another ride on screen.
- **Unknown results.** A network failure, an unreadable response or a 5xx response is shown as "the result is unknown: refresh to check", never as success.
- **Unconfirmed payment.** If completion returns `UNCONFIRMED_TEST`, the receipt says "Fare", not "You earned", and the total counts only captured payments. Retry resends the exact completion fields, so the idempotency key is the same: the server replays the completion and retries only the test capture. After sign-out the page no longer holds that command, so it says it can't safely retry.

Navigation links use the public centre of the server's test area (from `backend/local_routing.py`), never GPS, and open in a new tab with `noopener noreferrer`. Nothing is sent to a map service until the driver taps the link.

## Not supported by the contract, and shown as such

The page labels each of these "Not available yet" and never simulates a result:
- **Vehicle details** (make, model, plate) and adding or renewing a vehicle. Verification status and expiry are shown read-only from `driver_dashboard`.
- **Net earnings, payouts and expenses.** The history card sums `captured_gross_cents` of the listed trips only. That is test gross, not net pay, and not an all-time total.
- **Retrying an unconfirmed payment after re-login.** Completed trips appear in the dashboard history with their payment state, but the same-key retry is possible only while the page still holds the original completion. A reload also resets the CSRF marker; sign in again.

## What PostgreSQL holds after one trip

From `tests/test_pg_redis_driver_app.py`, after a full journey with one same-key offer retry and one wrong PIN:

| Table | Rows for the ride |
|---|---|
| `ride` | status `COMPLETED_TEST`, version 6 |
| `audit_event` (in order) | `REQUESTED`, `OFFERED`, `RESERVED_TEST`, `PAYMENT_AUTHORIZED_TEST`, `ASSIGNED_TEST`, `ARRIVED_TEST`, `PICKUP_PIN_ISSUED`, `IN_PROGRESS_TEST`, `COMPLETED_TEST`, `CAPTURE_RECORDED_TEST`. The retry adds no second `OFFERED`; the wrong PIN adds no event. |
| `offer` | 1 |
| `reservation` | 1, `COMPLETED_TEST`, fare 7600 |
| `synthetic_assignment_snapshot` | the vehicle the driver confirmed |
| `pickup_pin` | attempts 1 (the wrong PIN), consumed |
| `trip_start`, `trip_completion` | 1 each |
| `capture_journal_entry` | DEBIT 7600, CREDIT 7600 (balanced, simulated) |
| `driver_discovery` | after going offline: a newer epoch and no online lease |

Payment is simulated (`AUTHORIZED_TEST`, `CAPTURED_TEST`); no card is charged.

## Tests

- `tests/test_pg_redis_driver_app.py` runs in CI's real-service job. It checks that:
  - the page calls only allowlisted actions and keeps no browser storage
  - `/driver` is served under the protections, and Codex's workbench at `/` is unchanged
  - the full driver journey works over HTTP against the actual staging server, with the persisted rows above
  - after re-login, the recovery read returns the held ride with the driver's own fare, and the other driver sees nothing
- `tests/e2e_pg_driver_journey.py` also checks:
  - re-login recovering the offer and the held ride
  - the visible wrong-PIN message
  - the badge expiring with the lease (Playwright clock)
  - one offer, completion and capture in PostgreSQL
  - on desktop, an injected unconfirmed capture: the test rewrites one response, retry reuses the same key, and the real server then records exactly one capture

  It is the browser journey against the real `staging.py` entrypoint, in Chromium at 1280×800 and 390×844. At every step it checks there is no horizontal overflow and no page errors, and that feedback is visible in the viewport. CI's database job has no browser, so this file is outside its patterns. Run it with the same service variables as the integration suites:

      python -m unittest discover -s tests -p "e2e_pg_driver_journey.py" -v

## Security checks (#223 acceptance, driver UI)

`test_session_role_and_access_controls` runs in a real browser on the real staging server and checks:
- A driver session can't use passenger reads (403), and can't read an unknown or another driver's ride (404).
- The HttpOnly cookie without the CSRF marker is refused, and so is a cookie sent from another Origin (403).
- An unknown action (404) or an extra field such as `driver_id` (400) is refused, not ignored.
- Signing in elsewhere rotates the session. The page's next action returns to sign-in with "Your session ended", clears every driver panel, and the old marker gets 401. Signing out revokes it too.
- The page keeps nothing in `localStorage`, `sessionStorage` or readable cookies. The static test also bans `innerHTML`, `eval` and similar, so server text is only ever set as text.

There is no AI agent or model in the driver app. #223's agent tool gateway is a separate, Codex-owned proposal awaiting scope review.

## My business (#221 increment B)

Business management uses only #225's driver actions: `business`, `configure`, `issue_code`, `customers`, `set_note`, `remove_customer`, `propose`, `withdraw`, `proposals`, `upcoming`.
- **Settings:** name, booking horizon, notice, buffer, daily limit, marketplace mode, working days and hours (Houston). Saves use the server version, so a stale form is refused.
- **Invite codes:** single use, shown once and never stored by the page. A same-key replay says the code was already issued rather than inventing one. A successful code frees its key, so the next click creates a new code.
- **Customers:** listed with a private note and Remove (which asks for confirmation). Both writes send the customer's current version.
- **Proposals:**
  - The pickup is entered in Houston time, whatever the device's zone.
  - A double tap or an identical resubmission replays the same command, so it can't create a duplicate.
  - Proposed rides can be withdrawn.
  - When the customer accepts, the page says "ride requested". It never claims a booking or payment.
- **Upcoming:** the customer bookings that name this driver.

Tests on the real runtime:
- `test_business_actions_authorization_and_duplicates` checks:
  - passenger/driver role refusals, and another driver's customers being invisible and immutable
  - stale versions → 409; consent required; single-use code
  - same-key replays of configure, issue_code (no code on replay), propose and answer
  - only the intended passenger can answer; one ride per accepted proposal
- The browser tests `test_desktop_business_screens` and `test_mobile_business_screens` run the screens on the real `staging.py`, with the browser in another time zone. They check that a double tap and a resubmission leave one proposal. In SQL: CONFIRMED and WITHDRAWN proposals, 10:00 Houston pickup, the saved note, the customer REMOVED, and one invite code.

## Driver parity on #229 (decline, online status, navigation, readiness)

- **Decline:** `decline_invitation` removes the request for this driver and ride version only. It is persisted in `invitation_decline`, and an offer on it is refused afterwards. A same-key retry returns the original receipt.
- **Online status:** `driver_online_status` is read at sign-in, after going online or offline, and on Check status. It never names an area (the server does not return the published one).
  - "Online" shows only for `ACTIVE_LEASE` with a `CONFIRMED` publication, until `published_until`.
  - The other states show as Offline, Unavailable, On a trip (`BUSY`) or Unknown, each with its reason.
- **Navigation:** the server's `navigation_target` is shown as a local next-stop handoff ("Next stop: pickup · IAH", "Next stop: drop-off · Katy"), with no coordinates, link or provider call, as #229 specifies. The separate #219 optional Google/Apple pickup handoff (tap-only, public test-area centre, before the trip) is unchanged; links are cleared whenever hidden. The browser test asserts no request leaves the runtime origin.
- **Actionable requests:** cards are the `driver_invitations` rows that `driver_dashboard.invitations` still lists for the same ride and version; Decline disappears once an offer is sent.
- **Passenger context:** while assigned or at pickup, the driver sees the permitted alias "Test passenger (no contact relay)" and the passenger's own readiness (Coming out, At the car, or Not confirmed yet). Arrival resets readiness, because it's a new version. There is no phone, message relay or identity.
- **Persisted:** the audit trail now includes `DROPOFF_SET` and `READINESS_SET`; the drop-off is stored in `fixture_ride_itinerary`.

## Sign-in readiness (slow networks)
Sign-in reads vehicles, current rides, the dashboard and business before the driver screens appear; `#app[data-ready=true]` marks that point and `main[aria-busy]` marks any running action. A click while another action runs says "Still working on the last action" instead of being dropped silently. The browser journey re-logs in under 450 ms emulated latency (real responses) and makes one real Refresh click, which must show "Booked by passenger".
