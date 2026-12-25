-- SPDX-License-Identifier: AGPL-3.0-only
-- A decline is immutable evidence, not a ride transition or offer withdrawal.
ALTER TABLE command_receipt DROP CONSTRAINT command_receipt_command_check;
ALTER TABLE command_receipt ADD CHECK (command IN ('request','offer','reserve','release','cancel',
    'assign','arrive','release_assignment','cancel_assignment','issue_pickup_pin','start_ride','complete_ride',
    'decline_invitation'));
ALTER TABLE audit_event DROP CONSTRAINT audit_event_kind_check;
ALTER TABLE audit_event ADD CHECK (kind IN ('REQUESTED','OFFERED','RESERVED_TEST','RELEASED','CANCELED',
    'ASSIGNED_TEST','ARRIVED_TEST','PAYMENT_AUTHORIZED_TEST','PICKUP_PIN_ISSUED','IN_PROGRESS_TEST',
    'COMPLETED_TEST','CAPTURE_RECORDED_TEST','INVITATION_DECLINED'));

CREATE TABLE invitation_decline (
    ride_id uuid NOT NULL,
    ride_version bigint NOT NULL,
    driver_id uuid NOT NULL,
    declined_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (ride_id,ride_version,driver_id),
    FOREIGN KEY (ride_id,ride_version,driver_id)
        REFERENCES invitation(ride_id,ride_version,driver_id)
);

-- Both writers take the ride lock, then the exact invitation lock before
-- reading the other table. This also protects trusted direct insert paths.
CREATE FUNCTION guard_invitation_decline() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    r ride%ROWTYPE;
    deadline timestamptz;
BEGIN
    SELECT * INTO r FROM ride WHERE id=NEW.ride_id FOR UPDATE;
    IF NOT FOUND OR r.status<>'REQUESTED' OR r.version<>NEW.ride_version THEN
        RAISE EXCEPTION 'Decline unavailable' USING ERRCODE='RG001';
    END IF;
    SELECT expires_at INTO deadline FROM invitation WHERE ride_id=NEW.ride_id
        AND ride_version=NEW.ride_version AND driver_id=NEW.driver_id FOR UPDATE;
    IF NOT FOUND OR deadline<=clock_timestamp() OR r.window_start<=clock_timestamp()
        OR EXISTS (SELECT 1 FROM offer WHERE ride_id=NEW.ride_id
            AND ride_version=NEW.ride_version AND driver_id=NEW.driver_id) THEN
        RAISE EXCEPTION 'Decline unavailable' USING ERRCODE='RG001';
    END IF;
    NEW.declined_at := clock_timestamp();
    RETURN NEW;
END;
$$;
CREATE TRIGGER guard_invitation_decline BEFORE INSERT ON invitation_decline
    FOR EACH ROW EXECUTE FUNCTION guard_invitation_decline();
CREATE TRIGGER immutable_invitation_decline BEFORE UPDATE OR DELETE ON invitation_decline
    FOR EACH ROW EXECUTE FUNCTION reject_snapshot_mutation();

CREATE FUNCTION guard_offer_not_declined() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM 1 FROM ride WHERE id=NEW.ride_id FOR UPDATE;
    PERFORM 1 FROM invitation WHERE ride_id=NEW.ride_id
        AND ride_version=NEW.ride_version AND driver_id=NEW.driver_id FOR UPDATE;
    IF EXISTS (SELECT 1 FROM invitation_decline WHERE ride_id=NEW.ride_id
        AND ride_version=NEW.ride_version AND driver_id=NEW.driver_id) THEN
        RAISE EXCEPTION 'Invitation declined' USING ERRCODE='RG001';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER aa_guard_offer_not_declined BEFORE INSERT ON offer
    FOR EACH ROW EXECUTE FUNCTION guard_offer_not_declined();
