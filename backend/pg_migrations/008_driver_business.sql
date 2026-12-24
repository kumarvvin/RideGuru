-- SPDX-License-Identifier: AGPL-3.0-only
-- #189: driver businesses (#113, #114, #116) in PostgreSQL. Migration 008, after Codex's 006
-- (#199 dispatch presence) and #190's 007 (staff access), as agreed on #54.
--
-- Reuses Codex's driver, rider, ride, invitation and reservation. There is no second ride
-- table: a confirmed owner proposal becomes an ordinary REQUESTED ride with an ONLY
-- preference. The business rules are one SQL function, used by the commands and by a guard
-- on new holds, so hours, buffers and daily limits hold even for concurrent bookings.

CREATE TABLE driver_business (
    driver_id uuid PRIMARY KEY REFERENCES driver (id),
    name text NOT NULL CHECK (length(btrim(name)) BETWEEN 2 AND 60),
    booking_days smallint NOT NULL CHECK (booking_days BETWEEN 1 AND 7),
    notice_minutes smallint NOT NULL CHECK (notice_minutes BETWEEN 30 AND 1440),
    buffer_minutes smallint NOT NULL CHECK (buffer_minutes BETWEEN 0 AND 60),
    max_rides_per_day smallint NOT NULL CHECK (max_rides_per_day BETWEEN 1 AND 20),
    marketplace text NOT NULL CHECK (marketplace IN ('OWN_ONLY', 'FILL_GAPS')),
    workdays smallint[] NOT NULL CHECK (cardinality(workdays) BETWEEN 1 AND 7
        AND workdays <@ ARRAY[0, 1, 2, 3, 4, 5, 6]::smallint[]),
    day_start time NOT NULL,
    day_end time NOT NULL,
    version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (day_start < day_end)
);

-- Single-use invite codes. Only a SHA-256 of the code is kept; the owner sees the code once.
CREATE TABLE business_invite_code (
    digest text PRIMARY KEY CHECK (digest ~ '^[0-9a-f]{64}$'),
    driver_id uuid NOT NULL REFERENCES driver_business (driver_id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    used_by uuid REFERENCES rider (id),
    used_at timestamptz,
    CHECK (expires_at > created_at),
    CHECK ((used_by IS NULL) = (used_at IS NULL))
);
CREATE INDEX business_invite_open ON business_invite_code (driver_id, expires_at) WHERE used_at IS NULL;

-- Failed join attempts, kept even though the join is refused, for the hourly limit.
CREATE TABLE business_join_miss (
    rider_id uuid NOT NULL REFERENCES rider (id),
    at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX business_join_miss_recent ON business_join_miss (rider_id, at DESC);

CREATE TABLE business_customer (
    driver_id uuid NOT NULL REFERENCES driver_business (driver_id),
    rider_id uuid NOT NULL REFERENCES rider (id),
    status text NOT NULL CHECK (status IN ('ACTIVE', 'LEFT', 'REMOVED')),
    note text NOT NULL DEFAULT '' CHECK (length(note) <= 200),
    consent_at timestamptz NOT NULL,
    joined_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
    PRIMARY KEY (driver_id, rider_id)
);
CREATE INDEX business_customer_rider ON business_customer (rider_id) WHERE status = 'ACTIVE';

-- A rider's choice of one of their drivers for a ride. References the ride; copies nothing.
CREATE TABLE ride_driver_preference (
    ride_id uuid PRIMARY KEY REFERENCES ride (id),
    driver_id uuid NOT NULL REFERENCES driver_business (driver_id),
    policy text NOT NULL CHECK (policy IN ('ONLY', 'FIRST')),
    first_until timestamptz,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((policy = 'FIRST') = (first_until IS NOT NULL))
);
CREATE INDEX ride_driver_preference_driver ON ride_driver_preference (driver_id);

-- A ride the owner enters for a customer. Confirmed only by that rider; then ride_id is the
-- ordinary ride it became.
CREATE TABLE business_proposal (
    id uuid PRIMARY KEY,
    driver_id uuid NOT NULL,
    rider_id uuid NOT NULL,
    window_start timestamptz NOT NULL,
    window_end timestamptz NOT NULL,
    seats smallint NOT NULL CHECK (seats BETWEEN 1 AND 6),
    fare_cents bigint NOT NULL CHECK (fare_cents BETWEEN 1 AND 1000000),
    status text NOT NULL CHECK (status IN ('PROPOSED', 'CONFIRMED', 'DECLINED', 'WITHDRAWN', 'EXPIRED', 'UNAVAILABLE')),
    unavailable_reason text CHECK (unavailable_reason IN ('OUTSIDE_WORKING_HOURS', 'BUFFER', 'DAILY_LIMIT')),
    expires_at timestamptz NOT NULL,
    ride_id uuid UNIQUE REFERENCES ride (id),
    version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    decided_at timestamptz,
    FOREIGN KEY (driver_id, rider_id) REFERENCES business_customer (driver_id, rider_id),
    CHECK (window_start < window_end),
    CHECK ((status = 'CONFIRMED') = (ride_id IS NOT NULL)),
    CHECK ((status = 'UNAVAILABLE') = (unavailable_reason IS NOT NULL))
);
CREATE INDEX business_proposal_driver ON business_proposal (driver_id, window_start);
CREATE INDEX business_proposal_rider ON business_proposal (rider_id, window_start);

-- Idempotency and history for business commands, separate from Codex's ride command_receipt.
CREATE TABLE business_command_receipt (
    actor_id uuid NOT NULL,
    command text NOT NULL CHECK (command ~ '^[a-z_]+$'),
    idempotency_key uuid NOT NULL,
    payload_sha256 text NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    response jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (actor_id, command, idempotency_key)
);
CREATE TABLE business_event (
    id uuid PRIMARY KEY,
    driver_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind ~ '^[A-Z_]{3,40}$'),
    subject_id uuid,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX business_event_driver ON business_event (driver_id, occurred_at DESC);
CREATE FUNCTION reject_business_event_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Business events are append-only' USING ERRCODE = '23514';
END;
$$;
CREATE TRIGGER immutable_business_event BEFORE UPDATE OR DELETE ON business_event
    FOR EACH ROW EXECUTE FUNCTION reject_business_event_change();

-- The one rule for "can this owner take a ride at this time". NULL when they can; otherwise
-- why not. Commitments are held reservations and confirmed proposals still waiting for their
-- hold; `ride` is left out so a proposal's own ride doesn't block itself. Callers lock the
-- driver_business row first, which serializes everything that adds a commitment.
CREATE FUNCTION business_conflict(did uuid, rid uuid, s timestamptz, e timestamptz)
RETURNS text LANGUAGE plpgsql AS $$
DECLARE
    b driver_business;
    local timestamp := s AT TIME ZONE 'America/Chicago';
    gap interval;
    n integer;
BEGIN
    SELECT * INTO b FROM driver_business WHERE driver_id = did;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    IF NOT ((extract(isodow FROM local)::int - 1) = ANY (b.workdays))
       OR local::time < b.day_start OR local::time > b.day_end THEN
        RETURN 'OUTSIDE_WORKING_HOURS';
    END IF;
    gap := make_interval(mins => b.buffer_minutes);
    IF EXISTS (SELECT 1 FROM reservation r WHERE r.driver_id = did AND r.status = 'HELD_TEST'
               AND r.ride_id IS DISTINCT FROM rid
               AND tstzrange(r.window_start - gap, r.window_end + gap) && tstzrange(s, e))
       OR EXISTS (SELECT 1 FROM business_proposal p JOIN ride x ON x.id = p.ride_id
                  WHERE p.driver_id = did AND p.status = 'CONFIRMED' AND x.status = 'REQUESTED'
                  AND p.ride_id IS DISTINCT FROM rid
                  AND tstzrange(p.window_start - gap, p.window_end + gap) && tstzrange(s, e)) THEN
        RETURN 'BUFFER';
    END IF;
    SELECT count(*) INTO n FROM (
        SELECT r.ride_id FROM reservation r
        WHERE r.driver_id = did AND r.status IN ('HELD_TEST', 'COMPLETED_TEST') AND r.ride_id IS DISTINCT FROM rid
          AND (r.window_start AT TIME ZONE 'America/Chicago')::date = local::date
        UNION
        SELECT p.ride_id FROM business_proposal p JOIN ride x ON x.id = p.ride_id
        WHERE p.driver_id = did AND p.status = 'CONFIRMED' AND x.status = 'REQUESTED'
          AND p.ride_id IS DISTINCT FROM rid
          AND (p.window_start AT TIME ZONE 'America/Chicago')::date = local::date) q;
    IF n >= b.max_rides_per_day THEN
        RETURN 'DAILY_LIMIT';
    END IF;
    RETURN NULL;
END;
$$;

-- Guards on Codex's tables (#54). An ONLY ride is never offered to another driver; a FIRST ride
-- only once its window passed; an OWN_ONLY owner gets only their own customers' rides. These
-- raise Codex's candidate-local RG001 (#199), so discover() skips just that driver and Codex's
-- commands report DISPATCH_STALE; the reason is the message.
CREATE FUNCTION enforce_driver_preference() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    pref ride_driver_preference;
BEGIN
    SELECT * INTO pref FROM ride_driver_preference WHERE ride_id = NEW.ride_id;
    IF FOUND AND pref.driver_id <> NEW.driver_id
       AND (pref.policy = 'ONLY' OR clock_timestamp() < pref.first_until) THEN
        RAISE EXCEPTION 'PREFERRED_DRIVER' USING ERRCODE = 'RG001';
    END IF;
    IF pref.driver_id IS DISTINCT FROM NEW.driver_id AND EXISTS (
            SELECT 1 FROM driver_business WHERE driver_id = NEW.driver_id AND marketplace = 'OWN_ONLY') THEN
        RAISE EXCEPTION 'OWN_CUSTOMERS_ONLY' USING ERRCODE = 'RG001';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER driver_preference_invitation BEFORE INSERT ON invitation
    FOR EACH ROW EXECUTE FUNCTION enforce_driver_preference();
CREATE TRIGGER driver_preference_offer BEFORE INSERT ON offer
    FOR EACH ROW EXECUTE FUNCTION enforce_driver_preference();

-- The owner's hours, buffer and daily limit at hold time refuse with RGB01 and the reason.
CREATE FUNCTION enforce_business_rules() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    reason text;
BEGIN
    IF NEW.status <> 'HELD_TEST' THEN
        RETURN NEW;
    END IF;
    PERFORM 1 FROM driver_business WHERE driver_id = NEW.driver_id FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NEW;
    END IF;
    reason := business_conflict(NEW.driver_id, NEW.ride_id, NEW.window_start, NEW.window_end);
    IF reason IS NOT NULL THEN
        RAISE EXCEPTION '%', reason USING ERRCODE = 'RGB01';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER business_rules_reservation BEFORE INSERT ON reservation
    FOR EACH ROW EXECUTE FUNCTION enforce_business_rules();
