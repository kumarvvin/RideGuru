# RideGuru location selection and booking transactions

## Try the pilot

Run `python community_local.py` and visit http://127.0.0.1:8081/. Select **City ride**, choose **A**, search for **Katy 200**, and select the result. Choose **B** and select Downtown on the diagram. Set **Round trip** and submit once. Trips should contain two opposite legs. Use Drive to offer on one leg, then Trips to accept.

For an authenticated run use `python pilot_local.py` and the existing test accounts on port 8082. Do not enter personal information. The two modes have separate databases. Back up existing databases with servers stopped before the first migration. Demo schema 3 advances to 7 and pilot schema 6 advances to 8. Restore a pre-upgrade backup to run an older server. Restoring a backup discards newer changes.

## Scope

Search runs locally against 22 synthetic location records across nine areas and two airports. No search text is sent to a provider or stored by the server. The map displays approximate areas and a direct connector. Its background and line are illustrative. The optional routing adapter still operates on area centers. A different point inside an area does not change the modeled estimate. Same-area and airport-to-airport requests are unsupported. An airport service area must be present in the existing route table.

## API and storage

A passenger sends one POST to `/itineraries`. Example with placeholder dates to replace with upcoming timezone-aware timestamps within 30 days of submission.

```json
{
  "request_id": "example-key-0001",
  "origin_id": "v1-katy-1",
  "destination_id": "v1-downtown-0",
  "pickup_at": "<outbound ISO timestamp>",
  "return_at": "<return ISO timestamp or JSON null for one way>",
  "vehicle": "SEDAN",
  "seats": 2,
  "bags": 1
}
```

The authenticated pilot also accepts the existing experience object. The server derives service type and endpoints and validates vehicle, party, schedule and modeled arrival. Stops and equipment apply to both legs. The server reverses the endpoints on return. Each leg has its own driver offers, authorization, assignment, cancellation and payment lifecycle. Creation is atomic. Accepting one offer does not confirm the other leg. Legacy POST /requests stays available for zone-only clients. Old trips lack place selection.

| Relation | Invariant |
| --- | --- |
| trip_places | Versioned synthetic point ID, area, display name and bounded coordinates |
| itineraries | Unique rider and command key, immutable request digest and leg count |
| itinerary_legs | Unique ride, ordered leg per itinerary, distinct place references and link to the existing ride entity |
| audit and outbox | Ride creation and itinerary events share the transaction with the affected records |

The application enforces complete leg count and time ordering. Foreign keys, checks and insert triggers also enforce ride ownership and return endpoint reversal. An overlapping pickup change fails with HTTP 409. A driver invitation contains only the coarse route. Point IDs are added to the owning rider's request list and active assigned driver's assignment list. The synthetic catalog is public to the local client.

SQLite obtains a writer lock before reading state. The application stages the new ride records and invitations before publishing either leg. A failed write rolls back the entire database transaction. A successful first call returns HTTP 201 with the itinerary ID and ordered ride IDs. Replaying the same JSON content and key under the same passenger returns HTTP 200 and the same IDs. Changing the body under that key returns HTTP 409. A new key is a new booking. Identical real-world trips are not deduplicated across independent keys. The browser caches only an opaque pending key under a digest in session storage when available. After an uncertain response, check Trips before changing details or switching devices.

## Verification

```sh
python -m unittest discover -s tests -p 'test_community*.py'
python scripts/community_smoke.py
python scripts/pilot_first_ride_smoke.py
python scripts/pilot_first_ride_smoke.py --city
python scripts/pilot_return_route_smoke.py
```

The itinerary suite includes simultaneous independent writers, replay after restart, changed payload conflicts, injected second-leg and outbox failures, authorization boundaries, schedule conflicts and both predecessor schema upgrades. The authenticated HTTP tests include payment simulation, restart, pickup PIN, receipt, payout and repeat booking.

## Release limitations

The running SQLite store loads the local market in memory per transaction and serializes writers. The separate PostgreSQL reservation prototype has no itinerary integration. Before commercial use, integrate a reviewed geocoding and street-routing source, apply access controls and retention policies for real addresses, connect transactional PostgreSQL storage, test under representative load and failover, and verify the complete interface in supported browsers and devices. The pilot has no live dispatch or actual settlement.
