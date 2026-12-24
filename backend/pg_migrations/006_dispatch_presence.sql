-- SPDX-License-Identifier: AGPL-3.0-only
-- Synthetic catalog context and explicit discovery consent; no GPS history.
CREATE TABLE synthetic_dispatch_context (
    ride_id uuid PRIMARY KEY REFERENCES ride(id),
    pickup_catalog text NOT NULL CHECK (pickup_catalog IN
        ('IAH','HOU','Katy','West Houston','Cypress','Sugar Land','Downtown',
         'Galveston','Clear Lake','League City','Texas City')),
    mode text NOT NULL CHECK (mode IN ('NEARBY','SCHEDULED'))
);
CREATE FUNCTION guard_dispatch_context() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM 1 FROM ride WHERE id=NEW.ride_id AND status='REQUESTED' FOR UPDATE;
    IF NOT FOUND OR EXISTS (SELECT 1 FROM invitation WHERE ride_id=NEW.ride_id) THEN
        RAISE EXCEPTION 'Dispatch context unavailable' USING ERRCODE='RG001';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER guard_dispatch_context BEFORE INSERT ON synthetic_dispatch_context
    FOR EACH ROW EXECUTE FUNCTION guard_dispatch_context();
CREATE TRIGGER immutable_dispatch_context BEFORE UPDATE OR DELETE ON synthetic_dispatch_context
    FOR EACH ROW EXECUTE FUNCTION reject_snapshot_mutation();

-- Epoch is monotonic within the exact test schema; Redis only mirrors it.
CREATE TABLE driver_discovery (
    driver_id uuid PRIMARY KEY REFERENCES driver(id),
    epoch bigint NOT NULL CHECK (epoch BETWEEN 1 AND 9007199254740991),
    consent_until timestamptz,
    online_until timestamptz,
    CHECK ((consent_until IS NULL AND online_until IS NULL)
        OR (consent_until IS NOT NULL AND online_until IS NOT NULL
            AND online_until <= consent_until))
);
CREATE INDEX discovery_online ON driver_discovery(online_until,driver_id)
    WHERE online_until IS NOT NULL;

-- Separate provenance keeps the canonical invitation layout and old
-- migration fixtures unchanged. The deferred FK allows evidence first, then
-- the invitation in the same transaction; there can be no orphan provenance.
CREATE TABLE dispatch_invitation_provenance (
    ride_id uuid NOT NULL REFERENCES synthetic_dispatch_context(ride_id),
    ride_version bigint NOT NULL,
    driver_id uuid NOT NULL,
    source text NOT NULL,
    discovery_epoch bigint,
    PRIMARY KEY (ride_id,ride_version,driver_id),
    FOREIGN KEY (ride_id,ride_version,driver_id)
        REFERENCES invitation(ride_id,ride_version,driver_id)
        DEFERRABLE INITIALLY DEFERRED,
    CHECK ((source='REDIS_GEO' AND discovery_epoch BETWEEN 1 AND 9007199254740991
            AND discovery_epoch IS NOT NULL)
        OR (source='SCHEDULED_DB' AND discovery_epoch IS NULL))
);
CREATE TRIGGER immutable_dispatch_provenance BEFORE UPDATE OR DELETE ON dispatch_invitation_provenance
    FOR EACH ROW EXECUTE FUNCTION reject_snapshot_mutation();

-- Extension contract for the separately reviewed compliance migration (#191).
-- NULL vid checks driver-wide holds; a concrete vid checks both driver-wide
-- and vehicle-specific holds. VOLATILE reads fresh state after the driver
-- lock. No compliance data exists in this migration.
CREATE FUNCTION driver_dispatch_blocked(did uuid, vid uuid)
RETURNS boolean LANGUAGE sql VOLATILE AS $$ SELECT false $$;

-- All durable revalidation happens with ride then driver locked. Principal
-- disables lock the same driver, before changing disabled status (see below).
-- Historical fixture-only rides retain the original transaction contract.
CREATE FUNCTION dispatch_candidate_allowed(rid uuid, ver bigint, did uuid,
    src text, ep bigint, deadline timestamptz)
RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE
    r ride%ROWTYPE;
    d driver%ROWTYPE;
    context_mode text;
    checked_at timestamptz;
BEGIN
    SELECT * INTO r FROM ride WHERE id=rid FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    SELECT mode INTO context_mode FROM synthetic_dispatch_context WHERE ride_id=rid;
    IF context_mode IS NULL THEN RETURN src='FIXTURE'; END IF;
    IF src NOT IN ('REDIS_GEO','SCHEDULED_DB')
        OR (src='SCHEDULED_DB' AND context_mode<>'SCHEDULED')
        OR r.status<>'REQUESTED' OR r.version<>ver THEN
        RETURN false;
    END IF;
    SELECT * INTO d FROM driver WHERE id=did FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    checked_at=clock_timestamp();
    IF deadline<=checked_at OR deadline>r.window_start OR r.window_start<=checked_at
        OR NOT d.eligible OR d.verified_until<r.window_end
        OR driver_dispatch_blocked(did,NULL::uuid) IS NOT FALSE
        OR d.available_from>r.window_start OR d.available_until<r.window_end
        OR d.seat_capacity<r.seats
        OR NOT EXISTS (SELECT 1 FROM pilot_principal WHERE driver_id=did
                      AND role='driver' AND NOT disabled)
        OR EXISTS (SELECT 1 FROM active_driver_trip WHERE driver_id=did)
        OR EXISTS (SELECT 1 FROM reservation WHERE driver_id=did AND status='HELD_TEST'
                   AND tstzrange(window_start,window_end,'[)') &&
                       tstzrange(r.window_start,r.window_end,'[)')) THEN
        RETURN false;
    END IF;
    -- A capable ready vehicle must exist; lock the eligible vehicle through commit.
    PERFORM 1 FROM synthetic_vehicle v WHERE v.driver_id=did AND v.ready
        AND v.seat_capacity>=r.seats AND v.verified_until>=r.window_end
        AND driver_dispatch_blocked(did,v.id) IS FALSE
        ORDER BY v.id LIMIT 1 FOR SHARE;
    IF NOT FOUND THEN RETURN false; END IF;
    IF src='REDIS_GEO' THEN
        RETURN d.available_from<=checked_at AND d.available_until>checked_at
            AND NOT EXISTS (SELECT 1 FROM reservation WHERE driver_id=did AND status='HELD_TEST')
            AND EXISTS (SELECT 1 FROM driver_discovery
                 WHERE driver_id=did AND epoch=ep AND online_until>clock_timestamp()
                   AND consent_until>clock_timestamp()
                   AND deadline<=LEAST(online_until,consent_until));
    END IF;
    RETURN true;
END;
$$;

CREATE FUNCTION guard_dispatch_invitation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    evidence dispatch_invitation_provenance%ROWTYPE;
BEGIN
    -- Serialize with context creation, then use a fresh read under the lock.
    PERFORM 1 FROM ride WHERE id=NEW.ride_id FOR UPDATE;
    IF TG_OP='UPDATE' AND EXISTS (SELECT 1 FROM synthetic_dispatch_context WHERE ride_id=OLD.ride_id) THEN
        RAISE EXCEPTION 'Dispatch invitation immutable' USING ERRCODE='RG001';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM synthetic_dispatch_context WHERE ride_id=NEW.ride_id) THEN
        RETURN NEW;
    END IF;
    IF TG_OP='UPDATE' THEN
        RAISE EXCEPTION 'Dispatch invitation immutable' USING ERRCODE='RG001';
    END IF;
    SELECT * INTO evidence FROM dispatch_invitation_provenance
        WHERE ride_id=NEW.ride_id AND ride_version=NEW.ride_version AND driver_id=NEW.driver_id;
    IF NOT FOUND OR NOT dispatch_candidate_allowed(NEW.ride_id,NEW.ride_version,NEW.driver_id,
            evidence.source,evidence.discovery_epoch,NEW.expires_at)
       OR (evidence.source='SCHEDULED_DB' AND NOT EXISTS (
            SELECT 1 FROM ride WHERE id=NEW.ride_id
             AND window_start>=clock_timestamp()+interval '1 hour')) THEN
        RAISE EXCEPTION 'Dispatch invitation unavailable' USING ERRCODE='RG001';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER guard_dispatch_invitation BEFORE INSERT OR UPDATE ON invitation
    FOR EACH ROW EXECUTE FUNCTION guard_dispatch_invitation();

-- Offer and hold must still be authorized, even if consent was revoked after
-- the initial invitation or Redis is lost. Historical committed holds stand.
CREATE FUNCTION guard_dispatched_booking() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    invited invitation%ROWTYPE;
    evidence dispatch_invitation_provenance%ROWTYPE;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM synthetic_dispatch_context WHERE ride_id=NEW.ride_id) THEN
        RETURN NEW;
    END IF;
    SELECT * INTO invited FROM invitation
        WHERE ride_id=NEW.ride_id AND ride_version=NEW.ride_version AND driver_id=NEW.driver_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Dispatch authority changed' USING ERRCODE='RG001';
    END IF;
    SELECT * INTO evidence FROM dispatch_invitation_provenance
        WHERE ride_id=NEW.ride_id AND ride_version=NEW.ride_version AND driver_id=NEW.driver_id;
    IF NOT FOUND OR NOT dispatch_candidate_allowed(NEW.ride_id,NEW.ride_version,
        NEW.driver_id,evidence.source,evidence.discovery_epoch,invited.expires_at) THEN
        RAISE EXCEPTION 'Dispatch authority changed' USING ERRCODE='RG001';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER guard_dispatched_offer BEFORE INSERT ON offer
    FOR EACH ROW EXECUTE FUNCTION guard_dispatched_booking();
CREATE TRIGGER guard_dispatched_hold BEFORE INSERT ON reservation
    FOR EACH ROW EXECUTE FUNCTION guard_dispatched_booking();

CREATE FUNCTION revoke_discovery_epoch(did uuid) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    UPDATE driver_discovery SET epoch=epoch+1,consent_until=NULL,online_until=NULL
        WHERE driver_id=did AND online_until IS NOT NULL;
END;
$$;
CREATE FUNCTION invalidate_discovery_on_hold() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status='HELD_TEST' THEN
        PERFORM 1 FROM driver WHERE id=NEW.driver_id FOR UPDATE;
        PERFORM revoke_discovery_epoch(NEW.driver_id);
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invalidate_discovery_on_hold AFTER INSERT ON reservation
    FOR EACH ROW EXECUTE FUNCTION invalidate_discovery_on_hold();

CREATE FUNCTION invalidate_discovery_on_driver_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM revoke_discovery_epoch(NEW.id);
    RETURN NEW;
END;
$$;
CREATE TRIGGER invalidate_discovery_on_driver_change AFTER UPDATE ON driver
    FOR EACH ROW WHEN (OLD.eligible IS DISTINCT FROM NEW.eligible
        OR OLD.verified_until IS DISTINCT FROM NEW.verified_until
        OR OLD.available_from IS DISTINCT FROM NEW.available_from
        OR OLD.available_until IS DISTINCT FROM NEW.available_until
        OR OLD.seat_capacity IS DISTINCT FROM NEW.seat_capacity)
    EXECUTE FUNCTION invalidate_discovery_on_driver_change();

CREATE FUNCTION invalidate_discovery_on_disable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.role='driver' AND NEW.disabled AND NOT OLD.disabled THEN
        PERFORM 1 FROM driver WHERE id=NEW.driver_id FOR UPDATE;
        PERFORM revoke_discovery_epoch(NEW.driver_id);
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invalidate_discovery_on_disable BEFORE UPDATE OF disabled ON pilot_principal
    FOR EACH ROW EXECUTE FUNCTION invalidate_discovery_on_disable();
