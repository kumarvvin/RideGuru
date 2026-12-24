# Service rules: versioned, reviewed, and safe for rides already booked (#140)

Riders can book what the service rules allow: which airports and areas are served, which car types are
offered, how far ahead a ride can be booked and how many rides one rider can have open. Until now those
rules lived in several code files. This page explains how the operations team sees them in one place and
changes a few of them safely. Synthetic data only.

## What the team sees

**Team console → Service rules**. Every active team member can read it, including the auditor.

- The version in effect, since when, what is not offered right now, and the next scheduled change.
- **Every rule and where it comes from**: each rule's value and source file, and whether it can be changed
  here. Car types show their seats, bags by number of riders, and car age limit. Airports show their areas.
- Every version with its state, what it changes, who wrote and reviewed it, when it takes effect, and a
  history of each step.

`GET /admin/service-policy` returns the same data. `GET /public/service-policy` shows riders and drivers what
is not offered now and what changes next, with no staff details.

## What can be changed, and what can't

| Can change (new bookings only) | Can't change here |
| --- | --- |
| Turn an airport, an area or a car type off or back on | Prices, fees and the rate card (`/public/rates`) |
| Days ahead a ride can be booked: 1 to 30 (the code's maximum) | Driver offers, the 2x fare cap, commission |
| Open rides per rider: 1 to 20 (the code's maximum) | Waiting charge, free wait, no-show handling (#95) |
| | Driver and car checks (eligibility is never overridden) |

At least one car type, and at least one airport or city area, always stays on.

## How a change happens

1. **Draft.** Someone with `policy.propose` (Dispatch and operations, or the operations lead) drafts a
   version, starting from the rules in effect or the base rules, with a reason and an optional note. Notes
   are checked for phone numbers and emails, which are removed.
2. **Preview.** The draft's preview shows, for a chosen effective time, how many upcoming rides are in
   services it turns off (booked, and waiting for a driver), how many are past the new booking window, and
   how many riders have more open rides than the new limit. It also gives the rollback plan.
3. **Submit.** The author sets the effective time (from now to 30 days ahead). The preview at that moment is
   saved with the version.
4. **Review.** Someone else with `policy.publish` (Co-op admin, or the operations lead) approves or rejects
   it with a reason. **Nobody can approve their own version.** A version whose time passed before review
   can't be approved; submit it again.
5. **In effect.** From its effective time, the latest approved version applies. A publisher can cancel an
   approved version before its time. After that, the only way to change it is a new version.

Versions are never edited after submission and never deleted. Withdrawn and rejected versions stay in the
list. Each step goes in the staff audit log as `service-policy.*`.

**Rollback** is a new version that turns the service back on (reason: Restore service). Start it from the
base rules to undo everything at once.

## What riders and drivers see

- **Quotes.** A car type that's off is left out of the prices and listed as "Premium cars aren't offered
  right now." Prices of the other car types don't change. An area or airport that's off refuses the quote
  with "Rides in Katy aren't offered right now."
- **Booking.** New ride requests, itineraries and a driver's bookings for their own customers (#128) follow
  the rules in effect. A tighter limit shows its own number ("Pickup must be within the next 7 days").
- **Rides already booked keep their rules.** Each new ride records `service_policy_version`. A version never
  cancels, moves or re-prices a ride, and dispatch keeps working for rides booked earlier.

Spanish: the rider messages are in `web/i18n/es.json`, the console section in `web/i18n/admin-es.json`.

## Where it lives

- `backend/service_policy.py`: the catalog, checks, versions and workflow (a mixin on the market).
- Hooks: `quotes.quote`, `community_market.request` (also used by itineraries and the signed-in server),
  `driver_business` own-customer bookings.
- Stored in the `_service_policies` map in `backend/community_store.py`. It survives a restart and is a
  live log, so it never holds a ride back from archiving.
- Capabilities: `policy.propose` (OPERATIONS, LEAD), `policy.publish` (ADMIN, LEAD), shown in the
  permission view.
- Protected staging (`staging.py`) allows reading only: `GET /admin/service-policy` and
  `GET /public/service-policy`. Drafting and approving there need a later, reviewed change.

## Limits

- Area rules match the area names the trip resolves to (`zone`, `destination_zone`) and the airport code.
  A rule for part of an area, or by time of day, isn't supported.
- The quick demo shows one co-op's rules. Multiple cities or co-ops would need a version per city.
- Bounded, non-financial settings only. A change to prices or fees goes through the rate card's own
  versioning and its own proposal.
