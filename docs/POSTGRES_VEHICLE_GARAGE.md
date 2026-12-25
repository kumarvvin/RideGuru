# Protected PostgreSQL vehicle registrations (#234)

The internal garage service lets an authenticated synthetic driver submit and
read their own pending vehicle registrations. It uses the existing pilot
session and the driver linked to that session. The service accepts fixture
make and model, a `TEST`-prefixed plate, and one to six passenger seats.
There is no document upload or vehicle provider call.

`submit_registration` takes a driver session and a UUID request key. The same
key and normalized details return the same registration ID. Reusing a key
with changed details is refused. A normalized fixture plate can occur once
per test schema. PostgreSQL enforces uniqueness and stores the immutable
submission with its owner and time. `list_registrations` returns the owner's
latest submissions and reports whether the requested page was truncated.

A registration ID identifies a pending submission. It has no row in
`synthetic_vehicle` or authority to accept an offer, select a car or start an
assignment. Existing verified vehicles, bookings and snapshots keep their
current behavior. Staff decisions, renewal, assignment display metadata and
the protected HTTP and browser interfaces are subsequent increments.

Migration 014 is additive and validated after the pinned 012 and 013
candidates. Align to the exact integrated main commit after those migrations
land. Validation uses a disposable loopback PostgreSQL database and the
mandatory `test_postgres_vehicle_garage.py` selector.
