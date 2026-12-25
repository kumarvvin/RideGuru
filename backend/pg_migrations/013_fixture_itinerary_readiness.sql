-- SPDX-License-Identifier: AGPL-3.0-only
-- Protected synthetic catalog only; no coordinates, contact details or route service.
ALTER TABLE command_receipt DROP CONSTRAINT command_receipt_command_check;
ALTER TABLE command_receipt ADD CHECK (command IN ('request','offer','reserve','release','cancel',
    'assign','arrive','release_assignment','cancel_assignment','issue_pickup_pin','start_ride','complete_ride',
    'decline_invitation','set_dropoff','set_readiness'));
ALTER TABLE audit_event DROP CONSTRAINT audit_event_kind_check;
ALTER TABLE audit_event ADD CHECK (kind IN ('REQUESTED','OFFERED','RESERVED_TEST','RELEASED','CANCELED',
    'ASSIGNED_TEST','ARRIVED_TEST','PAYMENT_AUTHORIZED_TEST','PICKUP_PIN_ISSUED','IN_PROGRESS_TEST',
    'COMPLETED_TEST','CAPTURE_RECORDED_TEST','INVITATION_DECLINED','DROPOFF_SET','READINESS_SET'));

CREATE TABLE fixture_ride_itinerary (
    ride_id uuid PRIMARY KEY REFERENCES ride(id),
    ride_version bigint NOT NULL CHECK (ride_version > 0),
    dropoff_catalog text NOT NULL CHECK (dropoff_catalog IN
        ('IAH','HOU','Katy','West Houston','Cypress','Sugar Land','Downtown',
         'Galveston','Clear Lake','League City','Texas City')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE FUNCTION guard_fixture_itinerary() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM 1 FROM ride WHERE id=NEW.ride_id AND status='REQUESTED'
        AND version=NEW.ride_version FOR UPDATE;
    IF NOT FOUND OR EXISTS (SELECT 1 FROM invitation WHERE ride_id=NEW.ride_id) THEN
        RAISE EXCEPTION 'Fixture itinerary unavailable' USING ERRCODE='RG001';
    END IF;
    NEW.recorded_at := clock_timestamp();
    RETURN NEW;
END;
$$;
CREATE TRIGGER guard_fixture_itinerary BEFORE INSERT ON fixture_ride_itinerary
    FOR EACH ROW EXECUTE FUNCTION guard_fixture_itinerary();
CREATE TRIGGER immutable_fixture_itinerary BEFORE UPDATE OR DELETE ON fixture_ride_itinerary
    FOR EACH ROW EXECUTE FUNCTION reject_snapshot_mutation();

-- One latest synthetic readiness state per immutable assignment. A view must
-- match both the current held reservation and current ride version, and only
-- ASSIGNED_TEST/ARRIVED_TEST. Past state never authorizes arrival or start.
CREATE TABLE fixture_passenger_readiness (
    reservation_id uuid PRIMARY KEY REFERENCES synthetic_assignment_snapshot(reservation_id),
    ride_version bigint NOT NULL CHECK (ride_version > 0),
    state text NOT NULL CHECK (state IN ('COMING_OUT','AT_CAR')),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE FUNCTION guard_fixture_readiness() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    rid uuid;
BEGIN
    IF TG_OP='UPDATE' AND NEW.reservation_id<>OLD.reservation_id THEN
        RAISE EXCEPTION 'Assignment context immutable' USING ERRCODE='RG001';
    END IF;
    SELECT ride_id INTO rid FROM synthetic_assignment_snapshot WHERE reservation_id=NEW.reservation_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Readiness unavailable' USING ERRCODE='RG001';
    END IF;
    PERFORM 1 FROM ride WHERE id=rid AND version=NEW.ride_version
        AND status IN ('ASSIGNED_TEST','ARRIVED_TEST') FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Readiness unavailable' USING ERRCODE='RG001';
    END IF;
    PERFORM 1 FROM reservation WHERE id=NEW.reservation_id AND ride_id=rid
        AND status='HELD_TEST' FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Readiness unavailable' USING ERRCODE='RG001';
    END IF;
    NEW.updated_at := clock_timestamp();
    RETURN NEW;
END;
$$;
CREATE TRIGGER guard_fixture_readiness BEFORE INSERT OR UPDATE ON fixture_passenger_readiness
    FOR EACH ROW EXECUTE FUNCTION guard_fixture_readiness();
