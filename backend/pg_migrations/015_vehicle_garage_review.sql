-- SPDX-License-Identifier: AGPL-3.0-only
-- #234 vehicle garage: renewal requests, one independent staff decision per submission, the
-- approved display profile of a vehicle, and the vehicle label captured at assignment.
-- Everything here is synthetic test evidence; nothing is uploaded or sent to a provider.

-- A renewal asks staff to extend an existing vehicle's verification. evidence_version counts the
-- renewals of that vehicle, so a decision on an older submission is detectably stale.
CREATE TABLE fixture_vehicle_renewal (
    id uuid PRIMARY KEY,
    driver_id uuid NOT NULL,
    vehicle_id uuid NOT NULL,
    idempotency_key uuid NOT NULL,
    evidence_version integer NOT NULL CHECK (evidence_version >= 1),
    submitted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (vehicle_id, driver_id) REFERENCES synthetic_vehicle (id, driver_id),
    UNIQUE (driver_id, idempotency_key),
    UNIQUE (vehicle_id, evidence_version)
);
CREATE TRIGGER immutable_fixture_vehicle_renewal
    BEFORE UPDATE OR DELETE ON fixture_vehicle_renewal
    FOR EACH ROW EXECUTE FUNCTION reject_snapshot_mutation();

-- Exactly one decision per registration or renewal. An approval names the vehicle it created or
-- renewed and the validity it granted; a rejection changes no vehicle.
CREATE TABLE fixture_vehicle_review (
    id uuid PRIMARY KEY,
    registration_id uuid UNIQUE REFERENCES fixture_vehicle_registration (id),
    renewal_id uuid UNIQUE REFERENCES fixture_vehicle_renewal (id),
    decision text NOT NULL CHECK (decision IN ('APPROVED', 'REJECTED')),
    reason text NOT NULL CHECK (length(reason) BETWEEN 3 AND 280),
    reviewer_id uuid NOT NULL REFERENCES staff_member (principal_id),
    vehicle_id uuid REFERENCES synthetic_vehicle (id),
    verified_until timestamptz,
    decided_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((registration_id IS NULL) <> (renewal_id IS NULL)),
    CHECK ((decision = 'APPROVED') = (vehicle_id IS NOT NULL AND verified_until IS NOT NULL))
);
CREATE TRIGGER immutable_fixture_vehicle_review
    BEFORE UPDATE OR DELETE ON fixture_vehicle_review
    FOR EACH ROW EXECUTE FUNCTION reject_snapshot_mutation();

-- Display metadata of a vehicle created from an approved registration. Vehicles that predate the
-- garage (the seeded fixtures) have no profile, and their details read as unavailable.
CREATE TABLE fixture_vehicle_profile (
    vehicle_id uuid PRIMARY KEY REFERENCES synthetic_vehicle (id),
    registration_id uuid NOT NULL UNIQUE REFERENCES fixture_vehicle_registration (id),
    make text NOT NULL,
    model text NOT NULL,
    plate text NOT NULL UNIQUE
);
CREATE TRIGGER immutable_fixture_vehicle_profile
    BEFORE UPDATE OR DELETE ON fixture_vehicle_profile
    FOR EACH ROW EXECUTE FUNCTION reject_snapshot_mutation();

-- The booked-vehicle label is copied when the assignment snapshot is written, in the same
-- transaction, so later garage changes never rewrite booked history.
CREATE TABLE fixture_assignment_vehicle_label (
    reservation_id uuid PRIMARY KEY REFERENCES synthetic_assignment_snapshot (reservation_id),
    make text NOT NULL,
    model text NOT NULL,
    plate text NOT NULL,
    captured_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER immutable_fixture_assignment_vehicle_label
    BEFORE UPDATE OR DELETE ON fixture_assignment_vehicle_label
    FOR EACH ROW EXECUTE FUNCTION reject_snapshot_mutation();

CREATE FUNCTION capture_assignment_vehicle_label() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO fixture_assignment_vehicle_label (reservation_id, make, model, plate)
        SELECT NEW.reservation_id, p.make, p.model, p.plate
        FROM fixture_vehicle_profile p WHERE p.vehicle_id = NEW.vehicle_id;
    RETURN NEW;
END;
$$;
CREATE TRIGGER capture_assignment_vehicle_label AFTER INSERT ON synthetic_assignment_snapshot
    FOR EACH ROW EXECUTE FUNCTION capture_assignment_vehicle_label();
