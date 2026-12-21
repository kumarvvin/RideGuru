# Upgrade brief: what RideGuru has and what is being added

The project owner shared two briefs: a dark "premium" UI with full trip-lifecycle screens, and Uber parity plus RideGuru differentiators. This register maps each item to the current code so that work adds only what is missing and replaces nothing.

Decisions from the owner (December 2026):

- **Stack:** keep the current stack (one dependency-free `web/app.html`, the Expo phone app, the Python backend). No React or Zustand rewrite. Icons are inline SVG line icons, and motion is CSS.
- **Pickup PIN:** stays at 6 digits. The briefs ask for 4 digits, but a shorter PIN would weaken a safety check.
- **Codex's lane:** Claude also builds the items in identity, payments and dispatch, and flags each one as a cross-lane change in its PR (issue #54).
- **AI natural-language booking:** skipped for now.

Status key:

- **Have:** works today on web and phone.
- **Partial:** exists, but the brief asks for more.
- **Missing:** to build.

The Phase column says which PR delivers the item.

## Look and feel

| Item | Status | Notes | Phase |
|---|---|---|---|
| Dark theme, glowing route, gradient buttons | Have (PR #98) | Night look | — |
| Elevation tiers, ambient glow, hairline highlights, glass bars | Partial | Tune the tokens on top of #98 | A |
| Tabular numbers on fares, distances, timers | Missing | | A |
| Line icons instead of emoji | Missing | Inline SVG, stroke 1.75 | A |
| Sliding segmented control, spring sheets, press scale | Missing | CSS only; honours reduced motion | A |
| Toasts at the top that dismiss themselves | Partial | Today they sit at the bottom | A |
| Frosted bottom nav with icons | Partial | Frosted already; icons are missing | A |
| Sticky booking bar (distance, duration, Request) | Done in A (web) and B (phone) | Phone: pinned bar with the trip line | A, B |

## Rider

| Item | Status | Notes | Phase |
|---|---|---|---|
| Compare driver offers and accept one | Have | Offer cards on Trips | — |
| Offer card shows rating, payment type, what the driver keeps | Done in A | Rating shows from 3 ratings (signed-in); ETA is not meaningful for scheduled pickups | A |
| Flight number, live status, delay moves the pickup | Have | `flight_tracking.py`, `pilot_flight.py` | — |
| Terminal, door and baggage-claim guide | Done in B | Sample doors and zones, labelled as samples; real wayfinding data needs airport approval | B |
| Show pickup PIN card with copy | Partial | PIN is shown; card and copy are missing | A |
| Share live trip link | Have | `trip_share.py` | — |
| SOS and support drawer | Have | Safety report and 911 guidance | — |
| RideCheck when the car stops off-route | Done in B (stops) | Asks after 4 min standing still mid-trip, worked out on the rider's device. Route deviation is not checked yet | B |
| Chat with the driver | Have | `trip_contact.py` | — |
| Quick-reply chips in chat | Missing | | A |
| Photo of the exact pickup spot in chat | Missing | Size-capped image, synthetic only | D |
| Masked call | Have | `masked_call` | — |
| Trip complete: rating, tags, tip, receipt | Have | Tips in PR #97 | — |
| Receipt shows what the driver keeps | Partial | Fee shown; "driver keeps 95%" line is missing | A |
| Direct pay marked paid | Have | Driver marks it; rider sees it | — |
| Trips tab: Active / Upcoming / Past, rebook | Done in B | Ride again (signed in) uses the existing repeat route | B |
| Saved places (Home, Work) | Done in B | Kept on the device only, per rider | B |
| Switch to driver mode (test mode) | Have | Test-mode sheet | — |
| Multi-stop (up to 3) with live fare | Have | `experience.stops` | — |
| Round trip | Have | `return_at` | — |
| Comfort preferences (quiet, cabin temp, luggage help, pet, trunk) | Done in B | Never priced or used to choose drivers; Ride again keeps them | B |
| Favourite drivers after a completed trip | Have (signed-in) | `/favorites`, "Saved driver" chip on offers (Phase A) | — |
| Offer to favourites first | Have (signed-in) | `PREFERRED_FIRST`: the first invitation round goes only to the saved driver; a fixed 5-minute hold is not built | D (cross-lane) |
| Split fare with up to 3 co-riders | Missing | Payments | D (cross-lane) |
| Shared rides (co-riders, lower fare) | Have | `shared_rides.py` | — |
| AI natural-language booking | Skipped | Owner decision | — |

## Driver

| Item | Status | Notes | Phase |
|---|---|---|---|
| Invitation with countdown, net estimate, bid presets | Partial | Has expiry text and presets; progress bar and 2x2 grid are missing | A |
| Custom bid with live net and $/hour | Partial | Fare input exists; live net and $/hour are missing | A |
| Active trip steps: en route, arrived, PIN, in trip, complete | Have | Rides tab | — |
| PIN keypad | Partial | Text field | A |
| Mark direct payment received | Have | | — |
| Earnings: gross, fees, car costs, true net, direct-pay savings | Have | Earnings statement by period (`driver_statement.py`, `GET /driver/statement/{period}`) | C |
| Tax export (CSV) | Have | Per-trip CSV from the statement; areas only, never addresses; formula-safe cells | C |
| Calendar and availability | Have | Calendar tab | — |
| Shift planner: busy airport windows, chain drop-off and pickup | Partial | Return watch exists; suggested windows are missing | C |
| Rides tab: Upcoming / Pending bids / Completed | Partial | One list | C |
| My regulars | Have | My business (`driver_business.py`) | — |

## Phases

Each phase is its own draft PR, stacked on the night look (#98):

- **A:** Polish and small UI gaps.
- **B:** Rider additions.
- **C:** Driver money and planning.
- **D:** Cross-lane items, flagged for Codex (#54).
