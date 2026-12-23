# Cost-controlled underway pilot tracking (#175)

A separate increment of #167 on the signed-in synthetic pilot. Nothing is
automatically enabled on Railway or on an external map provider. The quick
demo still displays its simulated car and route; pre-pickup assigned maps
are unchanged.

After the server reports IN_PROGRESS (the existing verified pickup PIN and
test-payment authorization transition), the web and mobile TripTracker
replace the embedded map with a small "Live map paused during trip" label and
freshness/status text. The safety-review or pickup-change fallback also
omits the map. Driver navigation provider selection is reused, remains
driver-initiated, and protected staging still hides external links.

TripLive no longer looks up or returns cached road shape during signed-in
IN_PROGRESS. This is a cached shape lookup, not an OSRM API call in the
previous implementation; do not claim that every suppressed lookup was a
paid route request. The client does not instantiate the street/tile map in
this phase. It retains server-provided labeled arrival estimates, ride
state, help/SOS, contact, trip changes and completion. RideCheck uses its
existing local distance threshold, actual approved drop-off where present,
and fresh consented points, not a map provider. No new pickup simulator
snapshot is offered mid-trip.

Location consent remains explicit and the 30-second server freshness TTL
and revocation are unchanged. After start the existing foreground location
publisher is throttled to no more than one attempt per 12 seconds (previously
about 3 seconds); failure does not create a fast retry loop. No consent,
background location, retention or device tracking feature is added. Mobile
uses the local request time to expire old peer data and clears it on error;
both clients preserve explicit stop-sharing and server safety authorization.
Existing periodic safety-location reads and authoritative trip-state polling
remain, intentionally: reducing those requires separate safety review. A
device/network outage shows stale/unavailable instead of an inaccurate map.

This does not connect Redis or PostgreSQL to the running app. The present
pilot uses its existing ephemeral location buffer; future Redis work must
respect these phase and retention boundaries. For a continuously consented
simulator the interval ceiling changes from roughly 20 to at most 5 publish
attempts/minute (illustrative protocol budget only, not observed production
cost or guaranteed freshness). No actual third-party navigation launch or
device GPS test.

## Evidence and rollback

- Actual local SQLite/Pilot lifecycle with simulated checkout, valid pickup PIN,
  assignment/underway view, road-shape suppression, fresh 12s point, 30s expiry,
  consent withdrawal and payment completion.
- Separate quick-demo regression for simulated car and road shape preserved.
- Browser journey `underway_map_budget` tests rendered web actual functions with
  a synthetic in-progress view/point fixture (no start command is bypassed),
  counts map invocations and publish attempts, checks RideCheck, hidden/reset
  state, pre-pickup map and navigation link without launching it.
- `mobile_underway_map_budget` uses the exported mobile web build and a
  synthetic view fixture (real local backend assignment and consent, not a
  simulated authorization of START) to check map visibility and publisher
  cadence. No native-device certification.
- Build/check: `npm --prefix mobile run typecheck`, Expo web export,
  `python scripts/embed_i18n.py --check`, existing test suite and browser checks.

To roll back, revert this code; no schema/financial/consent changes. Keep
the existing protected staging release gates. Coordinate runtime PostgreSQL
and Redis separately after #172/#174 independent review.
