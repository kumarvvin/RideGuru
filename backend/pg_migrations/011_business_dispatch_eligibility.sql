-- SPDX-License-Identifier: AGPL-3.0-only
-- #207 (Claude, business SQL): the ride-scoped business eligibility predicate that #208's
-- discovery calls before it limits candidates, and the same rule in the durable guards.
-- Additive only: 001-010 are unchanged; 008's trigger function body is replaced so every
-- guard reads one rule. Synthetic test schemas only.

-- Why driver `did` may not be invited to ride `rid` right now; NULL when they may.
--   PREFERRED_DRIVER    the rider chose ONLY another driver, or FIRST another driver and that
--                       window is still open
--   OWN_CUSTOMERS_ONLY  the driver's business takes only rides booked with them
--   COMPLIANCE_HOLD     a driver-wide hold (#191, through #199's predicate; a hold on one car
--                       is checked per vehicle by #199's own query)
--   OUTSIDE_WORKING_HOURS / BUFFER / DAILY_LIMIT  the owner's own limits for this ride's window
-- Reads take FOR SHARE on driver_business so a concurrent settings change serializes with it.
-- Lock order everywhere: ride, then driver, then driver_business.
CREATE FUNCTION ride_driver_dispatch_reason(rid uuid, did uuid)
RETURNS text LANGUAGE plpgsql VOLATILE AS $$
DECLARE
    pref ride_driver_preference;
    own_only boolean;
    ws timestamptz;
    we timestamptz;
BEGIN
    SELECT * INTO pref FROM ride_driver_preference WHERE ride_id = rid;
    IF FOUND AND pref.driver_id <> did
       AND (pref.policy = 'ONLY' OR clock_timestamp() < pref.first_until) THEN
        RETURN 'PREFERRED_DRIVER';
    END IF;
    SELECT marketplace = 'OWN_ONLY' INTO own_only FROM driver_business WHERE driver_id = did FOR SHARE;
    IF own_only AND pref.driver_id IS DISTINCT FROM did THEN
        RETURN 'OWN_CUSTOMERS_ONLY';
    END IF;
    IF driver_dispatch_blocked(did, NULL::uuid) IS NOT FALSE THEN
        RETURN 'COMPLIANCE_HOLD';
    END IF;
    IF own_only IS NOT NULL THEN
        SELECT window_start, window_end INTO ws, we FROM ride WHERE id = rid;
        RETURN business_conflict(did, rid, ws, we);
    END IF;
    RETURN NULL;
END;
$$;

-- The predicate #208 looks up by name. Only an explicit false authorizes.
CREATE FUNCTION ride_driver_dispatch_blocked(rid uuid, did uuid)
RETURNS boolean LANGUAGE sql VOLATILE AS $$
    SELECT ride_driver_dispatch_reason(rid, did) IS NOT NULL
$$;

-- The ride-scoped part of the rule, for the durable guards. Hours, buffer and the daily
-- limit stay at hold time (008's enforce_business_rules, RGB01), where commitments are
-- serialized under the driver_business lock.
CREATE FUNCTION ride_driver_preference_reason(rid uuid, did uuid)
RETURNS text LANGUAGE plpgsql VOLATILE AS $$
DECLARE
    reason text := ride_driver_dispatch_reason(rid, did);
BEGIN
    RETURN CASE WHEN reason IN ('PREFERRED_DRIVER', 'OWN_CUSTOMERS_ONLY') THEN reason END;
END;
$$;

-- 008's invitation and offer guard, now on the shared rule (same RG001 candidate-local code
-- and message as before).
CREATE OR REPLACE FUNCTION enforce_driver_preference() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    reason text := ride_driver_preference_reason(NEW.ride_id, NEW.driver_id);
BEGIN
    IF reason IS NOT NULL THEN
        RAISE EXCEPTION '%', reason USING ERRCODE = 'RG001';
    END IF;
    RETURN NEW;
END;
$$;

-- A hold re-checks the rule, so an offer made before the rider chose ONLY (or before the
-- owner switched to OWN_ONLY) can't be reserved: Codex's reserve reports DISPATCH_STALE.
CREATE TRIGGER driver_preference_reservation BEFORE INSERT ON reservation
    FOR EACH ROW WHEN (NEW.status = 'HELD_TEST') EXECUTE FUNCTION enforce_driver_preference();
