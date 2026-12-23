# Operations workbench (#134)

The team console's Rides, Riders and drivers, and Overview sections now search the whole history, a page at a
time, instead of the newest 200 rides. Synthetic data only. Code: `backend/ops_workbench.py`, the archive queries
in `backend/community_store.py` (`_Archive.search`, `window_counts`, `people_index`), the screens in `web/admin.html`.

## Booking reference

- `RB-` and the first 8 hex digits of the ride's id, upper case, for example `RB-0AE343B0`.
- Derived from the id, never stored: the same after a restart, in the archive, and on every screen
  (rider receipt on web and phone, `GET /requests`, the console's table, panel and CSV).
- The internal id and the invoice number (`RG-YYYYMMDD-XXXXXXXX`, the same 8 digits) are unchanged.
- 8 hex digits can repeat across a very large history. A search by reference returns every match; the panel
  opens by the full id.

## Rides: `GET /admin/rides/search` (rides.read)

| Filter | Values | Notes |
|---|---|---|
| `q` | up to 80 characters | a booking reference, a ride id, or a person's id or username. Never an address. |
| `status` | comma list of REQUESTED, RECOVERY_PENDING, ASSIGNED, IN_PROGRESS, COMPLETED, CANCELLED, EXPIRED | |
| `vehicle` | SEDAN, COMFORT, XL, SUV, PREMIUM | one |
| `airport` | IAH, HOU | one |
| `profile` | PERSONAL, BUSINESS | the rider's trip profile |
| `flag` | comma list of late, recovery, unassigned, no_driver, safety | live rides only: archived ones are finished |
| `from`, `to` | YYYY-MM-DD | local calendar days, both included |
| `tz` | IANA name, default America/Chicago | |
| `sort` | newest (default), oldest | by pickup time, then id |
| `limit`, `offset` | 1–100, 0–5000 | past 5,000 rows in, narrow the filters |

An unknown filter or a bad value is refused with 400, never ignored.

Response: `items` (the console row plus `booking_ref`, `version`, `profile`, `flags`, `archived`), `total`, `live`,
`archived`, `offset`, `limit`, `complete`, `as_of`.

Rules
- Live rides come from the working set; archived rides from the database, filtered and counted there
  (`julianday()` so times booked with different offsets compare as instants). The two are merged in pickup order.
- If the archive can't be read, `total` and `archived` are null and `complete` is false. The console says
  "Total unknown", never 0.
- **late**: not started (REQUESTED, RECOVERY_PENDING or ASSIGNED) more than 5 minutes after pickup time.
- **no_driver**: REQUESTED with dispatch status SUPPORT_REQUIRED, or RECOVERY_PENDING with recovery status SUPPORT_REQUIRED.

## Ride panel: `GET /admin/rides/{id}`

Adds `booking_ref`, `version`, `flags`, `car` (the car pinned to the trip at assignment, #111), `recovery`
(status and the release that started it, from the timeline) and `allowed_actions`.

Allowed actions reuse existing endpoints only:
- RECOVERY_PENDING and the role has `recovery.act`: `retry` → `POST /requests/{id}/retry` with the ride's
  `expected_version`. Shown disabled, with the reason, when the retry limit (3) or cooldown applies or a
  replacement search is already active.
- ASSIGNED or IN_PROGRESS: `transfer`, never allowed. An assigned or active trip stays with its driver; a driver
  release starts recovery.
- A stale version gets 409 "Ride changed; refresh and retry"; a repeated `request_id` returns the first result.
  The audit log records the action once (a replay with the same `request_id` is not a second entry).

Opening an archived ride by id brings it back into the working set (existing store rule); the next archive pass
moves it back.

## Dashboard: `GET /admin/dashboard` (rides.read or ops.read)

`window` = today (local midnight to midnight), last_24h, or last_7d (six local days before today, and today);
`tz` as above. Rides are counted by pickup time in the window, live and archived:
awaiting_driver, recovery, assigned, in_progress, late, completed, cancelled, expired, total, completion_percent
(completed ÷ completed + cancelled + expired). With an unreadable archive, completed, cancelled, expired and total
are null and `complete` is false.

Drivers are counted now, each once, in this order: **busy** (assigned or on a trip), **held** (an eligibility issue,
for example NO_PROFILE), **available** (said available and not expired), **expired** (said available, time ran
out), **offline**. `declared_available` counts everyone who said they're available and hasn't expired, busy or held
included; `eligible_available` is the available count. `unavailable_reasons` counts held drivers by issue.

## People: `GET /admin/people/search` (people.read)

`kind` = rider (default) or driver; `q` = start of an id or username; `state`; `limit`, `offset`.

- Riders include every registered passenger account (signed-in mode) or demo rider, with or without trips.
  States: NO_TRIPS, HAS_TRIPS, ACTIVE_TRIP, DELETED (username hidden).
- Drivers include every driver account, profile and verification, plus drivers in history. State as on the
  dashboard; `verification` (NEEDS_REVIEW, PAUSED, …) where driver checks are on; `issues`.
- Rows carry no contact details or addresses.

## Console

- Overview: window buttons, ride and driver tiles, the time it was updated, an incomplete warning. A queue tile
  opens Rides filtered to it.
- Rides: search, status, needs-attention, class, airport and date filters; pages of 25; rows open by click or
  Enter; Escape closes the panel and returns focus. "Download this page (CSV)": the reference, times, route
  areas, status, class, people's ids and totals, no addresses.
- Riders and drivers: tabs, search, state filter, pages.
- Spanish: a language picker; the shell, Overview, Rides, Riders and drivers, and the ride panel are translated
  from `web/i18n/admin-es.json` (embedded by `scripts/embed_i18n.py`). Other sections are still English.
- Below 1,100 px wide, tables scroll inside themselves; the page never scrolls sideways.

## Data model for PostgreSQL (#131, not implemented)

Nothing new is stored. When rides move to PostgreSQL, the same queries need:

```sql
-- booking reference: computed, indexed for lookup
CREATE INDEX ride_ref ON rides ((upper(left(id::text, 8))));
CREATE INDEX ride_pickup ON rides (pickup_at DESC, id DESC);          -- pickup_at timestamptz
CREATE INDEX ride_status_pickup ON rides (status, pickup_at DESC);
CREATE INDEX ride_passenger_pickup ON rides (passenger_id, pickup_at DESC);
CREATE INDEX ride_driver_pickup ON rides (driver_id, pickup_at DESC);
```

Keyset pagination on `(pickup_at, id)` would replace offsets past the first pages.

## Tests

- `tests/test_ops_workbench.py`: 256 synthetic rides (240 archived); every page once, newest first, no
  duplicates; filter counts across live and archive; late and recovery flags; a reference after a restart;
  bad filters refused; unreadable archive reported as unknown; dashboard counts reconcile with the fixture;
  riders with no trips and new signed-in accounts; retry offered only to operations, stale and duplicate
  requests safe, one audit entry; no transfer for an assigned trip; the rider sees the same reference.
- `scripts/app_e2e.py ops_workbench`: dashboard tile to filtered rides, search by reference, filters, keyboard
  panel, CSV, people, Spanish, tablet width.

## Not done

- The admin API is not in the OpenAPI contract (`docs/api/app-openapi.json` covers the rider and driver apps).
- Searches and panel views are not audited; staff actions are.
- Spanish for the Safety, Dispatch, Driver checks, Cars, Money, Team and Audit sections.
- Data-volume qualification is deferred to #131/#132.
