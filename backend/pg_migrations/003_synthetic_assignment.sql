-- SPDX-License-Identifier: AGPL-3.0-only
-- Pre-start synthetic ride lifecycle; no payment or actual trip authorization.
ALTER TABLE ride DROP CONSTRAINT ride_status_check;
ALTER TABLE ride ADD CHECK (status IN
    ('REQUESTED','RESERVED_TEST','ASSIGNED_TEST','ARRIVED_TEST','CANCELED'));
ALTER TABLE command_receipt DROP CONSTRAINT command_receipt_command_check;
ALTER TABLE command_receipt ADD CHECK (command IN
    ('request','offer','reserve','release','cancel','assign','arrive','release_assignment','cancel_assignment'));
ALTER TABLE audit_event DROP CONSTRAINT audit_event_kind_check;
ALTER TABLE audit_event ADD CHECK (kind IN
    ('REQUESTED','OFFERED','RESERVED_TEST','RELEASED','CANCELED','ASSIGNED_TEST','ARRIVED_TEST'));

CREATE TABLE synthetic_vehicle (
    id uuid PRIMARY KEY,
    driver_id uuid NOT NULL REFERENCES driver(id),
    seat_capacity smallint NOT NULL CHECK (seat_capacity BETWEEN 1 AND 6),
    ready boolean NOT NULL DEFAULT false,
    verified_until timestamptz NOT NULL,
    UNIQUE (id, driver_id)
);
CREATE INDEX vehicle_by_driver ON synthetic_vehicle(driver_id);
-- A snapshot is immutable; the existing reservation is still the sole hold and
-- its exclusion constraint continues to protect the schedule until release.
ALTER TABLE reservation ADD UNIQUE (id, ride_id, driver_id, offer_id, fare_cents);
CREATE TABLE synthetic_assignment_snapshot (
    reservation_id uuid PRIMARY KEY,
    ride_id uuid NOT NULL,
    driver_id uuid NOT NULL,
    offer_id uuid NOT NULL,
    fare_cents bigint NOT NULL CHECK (fare_cents BETWEEN 1 AND 1000000),
    vehicle_id uuid NOT NULL,
    vehicle_seats smallint NOT NULL CHECK (vehicle_seats BETWEEN 1 AND 6),
    vehicle_verified_until timestamptz NOT NULL,
    assigned_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (reservation_id, ride_id, driver_id, offer_id, fare_cents)
        REFERENCES reservation(id, ride_id, driver_id, offer_id, fare_cents),
    FOREIGN KEY (vehicle_id, driver_id) REFERENCES synthetic_vehicle(id, driver_id)
);
CREATE INDEX assignment_by_ride ON synthetic_assignment_snapshot(ride_id, assigned_at DESC);
CREATE FUNCTION reject_snapshot_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Synthetic assignment snapshot is immutable' USING ERRCODE = '23514';
END;
$$;
CREATE TRIGGER immutable_assignment_snapshot BEFORE UPDATE OR DELETE ON synthetic_assignment_snapshot
    FOR EACH ROW EXECUTE FUNCTION reject_snapshot_mutation();
