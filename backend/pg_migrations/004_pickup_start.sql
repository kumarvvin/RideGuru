-- SPDX-License-Identifier: AGPL-3.0-only
-- Isolated test schema; durable readiness/start gates, no provider operations.
ALTER TABLE ride DROP CONSTRAINT ride_status_check;
ALTER TABLE ride ADD CHECK (status IN
    ('REQUESTED','RESERVED_TEST','ASSIGNED_TEST','ARRIVED_TEST','IN_PROGRESS_TEST','CANCELED'));
ALTER TABLE command_receipt DROP CONSTRAINT command_receipt_command_check;
ALTER TABLE command_receipt ADD CHECK (command IN
    ('request','offer','reserve','release','cancel','assign','arrive','release_assignment',
     'cancel_assignment','issue_pickup_pin','start_ride'));
ALTER TABLE audit_event DROP CONSTRAINT audit_event_kind_check;
ALTER TABLE audit_event ADD CHECK (kind IN
    ('REQUESTED','OFFERED','RESERVED_TEST','RELEASED','CANCELED','ASSIGNED_TEST','ARRIVED_TEST',
     'PAYMENT_AUTHORIZED_TEST','PICKUP_PIN_ISSUED','IN_PROGRESS_TEST'));

CREATE TABLE test_payment_authorization (
    reservation_id uuid PRIMARY KEY,
    ride_id uuid NOT NULL,
    driver_id uuid NOT NULL,
    offer_id uuid NOT NULL,
    fare_cents bigint NOT NULL CHECK (fare_cents BETWEEN 1 AND 1000000),
    currency text NOT NULL CHECK (currency = 'USD'),
    provider_reference uuid NOT NULL UNIQUE,
    valid_until timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    status text NOT NULL DEFAULT 'AUTHORIZED_TEST' CHECK (status IN ('AUTHORIZED_TEST','VOID_REQUIRED')),
    CHECK (valid_until > recorded_at),
    FOREIGN KEY (reservation_id, ride_id, driver_id, offer_id, fare_cents)
        REFERENCES reservation(id, ride_id, driver_id, offer_id, fare_cents)
);

CREATE TABLE pickup_pin (
    reservation_id uuid PRIMARY KEY REFERENCES synthetic_assignment_snapshot(reservation_id),
    issue_key uuid NOT NULL,
    verifier text NOT NULL CHECK (verifier ~ '^[0-9a-f]{64}$'),
    attempts smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5),
    issued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz,
    revoked_at timestamptz,
    CHECK (expires_at > issued_at),
    CHECK (consumed_at IS NULL OR revoked_at IS NULL)
);

CREATE TABLE trip_start (
    reservation_id uuid PRIMARY KEY REFERENCES pickup_pin(reservation_id),
    ride_id uuid NOT NULL UNIQUE,
    driver_id uuid NOT NULL UNIQUE,
    offer_id uuid NOT NULL,
    fare_cents bigint NOT NULL,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (reservation_id) REFERENCES test_payment_authorization(reservation_id),
    FOREIGN KEY (reservation_id, ride_id, driver_id, offer_id, fare_cents)
        REFERENCES reservation(id, ride_id, driver_id, offer_id, fare_cents)
);
-- No completion command in this increment; an active start holds the driver.
-- Future completion must release this constraint transactionally, not delete history.
CREATE TRIGGER immutable_trip_start BEFORE UPDATE OR DELETE ON trip_start
    FOR EACH ROW EXECUTE FUNCTION reject_snapshot_mutation();

-- Existing pre-start cancel/release paths already lock the reservation. Revoke
-- its PIN and record a void obligation transactionally; no external charge/void.
-- Do not allow any legacy close command to close an underway reservation.
CREATE FUNCTION close_pickup_gates() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status = 'HELD_TEST' AND NEW.status <> 'HELD_TEST' THEN
        IF EXISTS (SELECT 1 FROM trip_start WHERE reservation_id=OLD.id) THEN
            RAISE EXCEPTION 'Started reservation cannot be closed by pre-start command' USING ERRCODE='23514';
        END IF;
        UPDATE pickup_pin SET revoked_at=clock_timestamp()
            WHERE reservation_id=OLD.id AND consumed_at IS NULL AND revoked_at IS NULL;
        UPDATE test_payment_authorization SET status='VOID_REQUIRED'
            WHERE reservation_id=OLD.id AND status='AUTHORIZED_TEST';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER close_pickup_gates BEFORE UPDATE OF status ON reservation
    FOR EACH ROW EXECUTE FUNCTION close_pickup_gates();
