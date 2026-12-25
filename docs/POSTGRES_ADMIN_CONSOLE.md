<!-- SPDX-License-Identifier: AGPL-3.0-only -->
# Staff console on the protected PostgreSQL runtime (#228)

`GET /admin` serves `web/admin-pg.html` when staff mode is on (`STAGING_PG_STAFF_TEST_PASSWORDS`, fresh schema). It is **read-only**, uses only the #228 staff read actions, and shows synthetic test rows from PostgreSQL. There's no mock data, local storage, `innerHTML` or third-party request.

## Views and who sees them
Tabs are shown from `staff_session.capabilities`. The server is authoritative: the browser test calls each refused action through the page's own request path and expects the refusal.

| View | Actions | Shown for | Fixture roles |
|---|---|---|---|
| Overview | `ops_overview`, `ops_attention` | `rides.read` | all five |
| Rides (filter, paging, detail with reservations, assignments, timeline) | `ops_rides`, `ops_ride` | `rides.read` | all five |
| Drivers & riders | `ops_drivers`, `ops_riders` | `people.read` | all five |
| Support (state/priority/overdue filters, offset paging, case detail) | `support_queue`, `support_detail` | `cases.read` or `finance.decide` | lead, support, treasurer (finance escalations only), auditor |
| Compliance holds | `compliance_holds` | `drivers.read` | lead, auditor |
| Finance (Houston-day period, totals, journal check, rides, drivers, exceptions) | `finance_*` | `finance.read` | lead, treasurer, auditor |
| Team & audit | `staff_roster`, `staff_audit` | `audit.read` | lead, auditor |

Errors: a 401 returns to sign-in ("Your session ended"); a 403 shows "Your role can't see this view."; a 404 on a case shows "That case isn't visible to your role." A ride or driver account is refused at sign-in.

## Not available
- Any staff command: assign, message, place or lift holds, reviews, role changes.
- Net earnings, payouts and settlement. Finance shows recorded gross test captures.
- **Holds are two different things, shown separately:**
  - **Compliance holds** come from `active_compliance_hold`: `compliance_holds` and `drivers_on_hold` in the overview, `compliance_holds` per driver.
  - **Held reservations** are seats in `HELD_TEST` (`held_reservations`; the older `active_holds` field means the same).
- **Dispatchable now** (`eligible_now`): the driver is eligible and verified, with at least one ready, verified vehicle that the canonical `driver_dispatch_blocked` predicate doesn't block. A driver-wide hold blocks every vehicle; a vehicle hold blocks only that vehicle.

## Tests
`tests/e2e_pg_admin_console.py`: real staging server, staff fixtures, and a real completed ride, support case, hold and ledger rows.
- Covers lead (desktop) and operations (390px).
- Covers treasurer (390px), support (desktop) and auditor (390px).
- Checks the visible tab set for each role, server refusals, session end, no horizontal overflow and no request leaving the origin.
- Static check: only staff contract actions; no storage, cookies, HTML injection or external URLs.
