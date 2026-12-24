-- SPDX-License-Identifier: AGPL-3.0-only
-- Isolated test schema; completion and gross capture journal, no money movement.
ALTER TABLE ride DROP CONSTRAINT ride_status_check;
ALTER TABLE ride ADD CHECK (status IN ('REQUESTED','RESERVED_TEST','ASSIGNED_TEST',
    'ARRIVED_TEST','IN_PROGRESS_TEST','COMPLETED_TEST','CANCELED'));
ALTER TABLE reservation DROP CONSTRAINT reservation_status_check;
ALTER TABLE reservation ADD CHECK (status IN ('HELD_TEST','RELEASED','CANCELED','COMPLETED_TEST'));
ALTER TABLE command_receipt DROP CONSTRAINT command_receipt_command_check;
ALTER TABLE command_receipt ADD CHECK (command IN ('request','offer','reserve','release','cancel',
    'assign','arrive','release_assignment','cancel_assignment','issue_pickup_pin','start_ride','complete_ride'));
ALTER TABLE audit_event DROP CONSTRAINT audit_event_kind_check;
ALTER TABLE audit_event ADD CHECK (kind IN ('REQUESTED','OFFERED','RESERVED_TEST','RELEASED','CANCELED',
    'ASSIGNED_TEST','ARRIVED_TEST','PAYMENT_AUTHORIZED_TEST','PICKUP_PIN_ISSUED','IN_PROGRESS_TEST',
    'COMPLETED_TEST','CAPTURE_RECORDED_TEST'));
ALTER TABLE test_payment_authorization DROP CONSTRAINT test_payment_authorization_status_check;
ALTER TABLE test_payment_authorization ADD CHECK (status IN ('AUTHORIZED_TEST','VOID_REQUIRED',
    'CAPTURE_REQUIRED','CAPTURE_EXCEPTION','CAPTURED_TEST'));
ALTER TABLE test_payment_authorization ADD UNIQUE (reservation_id,provider_reference,fare_cents,currency);

-- Keep trip_start immutable, but enforce one active trip, not one lifetime trip.
ALTER TABLE trip_start DROP CONSTRAINT trip_start_driver_id_key;
ALTER TABLE trip_start ADD UNIQUE (reservation_id,driver_id);
CREATE TABLE active_driver_trip (
    driver_id uuid PRIMARY KEY,
    reservation_id uuid UNIQUE NOT NULL,
    FOREIGN KEY (reservation_id,driver_id) REFERENCES trip_start(reservation_id,driver_id)
);
-- Migration 004 supported starts but no completions; all historical starts are active.
INSERT INTO active_driver_trip(driver_id,reservation_id) SELECT driver_id,reservation_id FROM trip_start;
CREATE FUNCTION register_active_start() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO active_driver_trip(driver_id,reservation_id) VALUES (NEW.driver_id,NEW.reservation_id);
    RETURN NEW;
END;
$$;
CREATE TRIGGER register_active_start AFTER INSERT ON trip_start
    FOR EACH ROW EXECUTE FUNCTION register_active_start();

CREATE TABLE trip_completion (
    reservation_id uuid PRIMARY KEY REFERENCES trip_start(reservation_id),
    completed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER immutable_trip_completion BEFORE UPDATE OR DELETE ON trip_completion
    FOR EACH ROW EXECUTE FUNCTION reject_snapshot_mutation();

-- One immutable evidence/journal row is a structurally balanced gross posting.
-- Credit unallocated ride funds, NOT driver net earnings or platform revenue.
CREATE TABLE capture_journal (
    reservation_id uuid PRIMARY KEY REFERENCES trip_completion(reservation_id),
    authorization_reference uuid NOT NULL,
    capture_reference uuid NOT NULL UNIQUE,
    amount_cents bigint NOT NULL CHECK (amount_cents BETWEEN 1 AND 1000000),
    currency text NOT NULL CHECK (currency='USD'),
    captured_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (captured_at <= recorded_at),
    FOREIGN KEY (reservation_id,authorization_reference,amount_cents,currency)
        REFERENCES test_payment_authorization(reservation_id,provider_reference,fare_cents,currency)
);
CREATE TRIGGER immutable_capture_journal BEFORE UPDATE OR DELETE ON capture_journal
    FOR EACH ROW EXECUTE FUNCTION reject_snapshot_mutation();
CREATE VIEW capture_journal_entry AS
    SELECT reservation_id,currency,'PROCESSOR_RECEIVABLE'::text AS account,
           'DEBIT'::text AS side,amount_cents AS cents FROM capture_journal
    UNION ALL
    SELECT reservation_id,currency,'UNALLOCATED_RIDE_FUNDS'::text AS account,
           'CREDIT'::text AS side,amount_cents AS cents FROM capture_journal;

-- Preserve captured evidence even if an old writer tries to change the auth.
CREATE FUNCTION guard_captured_authorization() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status='CAPTURED_TEST' THEN
        RAISE EXCEPTION 'Captured authorization is immutable' USING ERRCODE='23514';
    END IF;
    IF TG_OP='UPDATE' AND NEW.status='CAPTURED_TEST' AND NOT EXISTS (
            SELECT 1 FROM capture_journal WHERE reservation_id=OLD.reservation_id) THEN
        RAISE EXCEPTION 'Capture journal required' USING ERRCODE='23514';
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER guard_captured_authorization BEFORE UPDATE OR DELETE ON test_payment_authorization
    FOR EACH ROW EXECUTE FUNCTION guard_captured_authorization();

-- A completion transaction alone may close an active hold; closing previously
-- completed reservations again is not supported. Pre-start behavior unchanged.
CREATE OR REPLACE FUNCTION close_pickup_gates() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status='COMPLETED_TEST' AND NEW.status<>OLD.status THEN
        RAISE EXCEPTION 'Completed reservation is closed' USING ERRCODE='23514';
    END IF;
    IF OLD.status='HELD_TEST' AND NEW.status<>'HELD_TEST' THEN
        IF NEW.status='COMPLETED_TEST' THEN
            IF NOT EXISTS (SELECT 1 FROM trip_completion WHERE reservation_id=OLD.id)
                OR NOT EXISTS (SELECT 1 FROM test_payment_authorization WHERE reservation_id=OLD.id
                               AND status IN ('CAPTURE_REQUIRED','CAPTURE_EXCEPTION')) THEN
                RAISE EXCEPTION 'Completion evidence and capture obligation required' USING ERRCODE='23514';
            END IF;
            DELETE FROM active_driver_trip WHERE reservation_id=OLD.id AND driver_id=OLD.driver_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Active trip required' USING ERRCODE='23514';
            END IF;
        ELSE
            IF EXISTS (SELECT 1 FROM trip_start WHERE reservation_id=OLD.id) THEN
                RAISE EXCEPTION 'Started reservation cannot be closed by pre-start command' USING ERRCODE='23514';
            END IF;
            UPDATE pickup_pin SET revoked_at=clock_timestamp()
                WHERE reservation_id=OLD.id AND consumed_at IS NULL AND revoked_at IS NULL;
            UPDATE test_payment_authorization SET status='VOID_REQUIRED'
                WHERE reservation_id=OLD.id AND status='AUTHORIZED_TEST';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

-- Enforce the completed/captured aggregates at COMMIT as well as in service
-- commands. This permits the multi-statement transaction but rejects a partial
-- privileged write that leaves history, assignment or ledger inconsistent.
CREATE FUNCTION completion_commit_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM reservation r JOIN ride d ON d.id=r.ride_id
                   JOIN trip_start s ON s.reservation_id=r.id
                   JOIN test_payment_authorization a ON a.reservation_id=r.id
                   WHERE r.id=NEW.reservation_id AND r.status='COMPLETED_TEST'
                   AND d.status='COMPLETED_TEST' AND r.closed_at=NEW.completed_at
                   AND NEW.completed_at>=s.started_at AND NEW.completed_at<=clock_timestamp()
                   AND a.status IN ('CAPTURE_REQUIRED','CAPTURE_EXCEPTION','CAPTURED_TEST'))
        OR EXISTS (SELECT 1 FROM active_driver_trip WHERE reservation_id=NEW.reservation_id) THEN
        RAISE EXCEPTION 'Incomplete trip completion transaction' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE CONSTRAINT TRIGGER completion_commit_guard AFTER INSERT ON trip_completion
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION completion_commit_guard();

CREATE FUNCTION capture_commit_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM test_payment_authorization a JOIN trip_completion c USING(reservation_id)
                   JOIN reservation r ON r.id=a.reservation_id
                   WHERE a.reservation_id=NEW.reservation_id AND a.status='CAPTURED_TEST'
                   AND r.status='COMPLETED_TEST' AND NEW.captured_at>=c.completed_at
                   AND NEW.captured_at<a.valid_until AND NEW.captured_at<=clock_timestamp()) THEN
        RAISE EXCEPTION 'Incomplete or invalid capture journal transaction' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE CONSTRAINT TRIGGER capture_commit_guard AFTER INSERT ON capture_journal
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION capture_commit_guard();
