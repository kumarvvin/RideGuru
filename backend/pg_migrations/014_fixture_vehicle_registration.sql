-- SPDX-License-Identifier: AGPL-3.0-only
-- An immutable submission is evidence for later review. It is not a vehicle
-- in synthetic_vehicle and cannot participate in dispatch or assignments.
CREATE TABLE fixture_vehicle_registration (
    id uuid PRIMARY KEY,
    driver_id uuid NOT NULL REFERENCES driver(id),
    idempotency_key uuid NOT NULL,
    make text NOT NULL CHECK (make = btrim(make) AND make ~ '^[A-Z0-9][A-Z0-9 ./&+''()-]{0,29}$'),
    model text NOT NULL CHECK (model = btrim(model) AND model ~ '^[A-Za-z0-9][A-Za-z0-9 ./&+''()-]{0,39}$'),
    plate text NOT NULL UNIQUE CHECK (plate ~ '^TEST[A-Z0-9]{1,4}$'),
    seats smallint NOT NULL CHECK (seats BETWEEN 1 AND 6),
    submitted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (driver_id, idempotency_key)
);

CREATE INDEX fixture_vehicle_registration_by_driver
    ON fixture_vehicle_registration (driver_id, submitted_at DESC, id DESC);

CREATE TRIGGER immutable_fixture_vehicle_registration
    BEFORE UPDATE OR DELETE ON fixture_vehicle_registration
    FOR EACH ROW EXECUTE FUNCTION reject_snapshot_mutation();
