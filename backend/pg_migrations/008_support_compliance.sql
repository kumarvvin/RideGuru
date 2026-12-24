-- SPDX-License-Identifier: AGPL-3.0-only
-- #191 support cases and compliance holds (Claude). Agreed number 009 (after Codex's 006 #199,
-- #190's 007 and #189's 008); 008 on this branch until #189 lands. Synthetic test schemas only.

-- One case per report. Its queue state is computed from the facts, in #135's order.
CREATE TABLE support_case (
    id uuid PRIMARY KEY,
    reporter_id uuid NOT NULL REFERENCES pilot_principal (id),
    reporter_role text NOT NULL CHECK (reporter_role IN ('passenger', 'driver')),
    ride_id uuid REFERENCES ride (id),
    category text NOT NULL CHECK (category IN ('SOS','SAFETY','MISMATCH','LOST_ITEM','PAYMENT','BOOKING','SERVICE')),
    priority text NOT NULL CHECK (priority IN ('P1','P2','P3')),
    due_at timestamptz NOT NULL,
    owner_id uuid REFERENCES staff_member (principal_id),
    escalated_to text CHECK (escalated_to IN ('SAFETY','FINANCE')),
    waiting_on_reporter boolean NOT NULL DEFAULT false,
    closure text CHECK (closure ~ '^[A-Z_]{3,40}$'),
    closed_at timestamptz,
    state text GENERATED ALWAYS AS (CASE
        WHEN closure IS NOT NULL THEN 'RESOLVED'
        WHEN waiting_on_reporter THEN 'WAITING'
        WHEN escalated_to IS NOT NULL THEN 'ESCALATED'
        WHEN owner_id IS NOT NULL THEN 'ASSIGNED'
        ELSE 'UNASSIGNED' END) STORED,
    version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (reporter_id, reporter_role) REFERENCES pilot_principal (id, role),
    CHECK ((closure IS NULL) = (closed_at IS NULL)),
    CHECK (due_at > created_at)
);
CREATE INDEX support_case_queue ON support_case (state, due_at, id);
CREATE INDEX support_case_reporter ON support_case (reporter_id, created_at DESC);
CREATE INDEX support_case_owner ON support_case (owner_id) WHERE closure IS NULL;

-- Everything that happened, append-only. REPORTER rows are what the reporter may see.
CREATE TABLE case_event (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES support_case (id),
    actor_id uuid NOT NULL REFERENCES pilot_principal (id),
    kind text NOT NULL CHECK (kind ~ '^[A-Z_]{3,30}$'),
    visibility text NOT NULL CHECK (visibility IN ('STAFF', 'REPORTER')),
    body text CHECK (length(body) <= 500),
    data jsonb NOT NULL DEFAULT '{}'::jsonb,
    case_version bigint NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX case_event_by_case ON case_event (case_id, occurred_at, id);

CREATE TABLE case_owner_history (
    case_id uuid NOT NULL REFERENCES support_case (id),
    owner_id uuid NOT NULL REFERENCES staff_member (principal_id),
    assigned_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    ended_at timestamptz,
    PRIMARY KEY (case_id, assigned_at)
);
CREATE UNIQUE INDEX case_one_open_owner ON case_owner_history (case_id) WHERE ended_at IS NULL;

-- Compliance holds on a driver, or on one of their vehicles. Never edited; lifting adds a row.
CREATE TABLE compliance_hold (
    id uuid PRIMARY KEY,
    driver_id uuid NOT NULL REFERENCES driver (id),
    vehicle_id uuid,
    reason_code text NOT NULL CHECK (reason_code IN
        ('DOCUMENT_EXPIRED','INSURANCE_LAPSE','VEHICLE_INSPECTION','IDENTITY_CHECK','SAFETY_REVIEW')),
    case_id uuid REFERENCES support_case (id),
    note text CHECK (length(note) <= 280),
    placed_by uuid NOT NULL REFERENCES staff_member (principal_id),
    placed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (vehicle_id, driver_id) REFERENCES synthetic_vehicle (id, driver_id)
);
CREATE TABLE compliance_hold_lift (
    hold_id uuid PRIMARY KEY REFERENCES compliance_hold (id),
    lifted_by uuid NOT NULL REFERENCES staff_member (principal_id),
    reason text NOT NULL CHECK (length(reason) BETWEEN 3 AND 280),
    lifted_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX compliance_hold_driver ON compliance_hold (driver_id, placed_at DESC);
CREATE VIEW active_compliance_hold AS
    SELECT h.* FROM compliance_hold h
    WHERE NOT EXISTS (SELECT 1 FROM compliance_hold_lift l WHERE l.hold_id = h.id);

CREATE FUNCTION reject_support_history_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Case and compliance history is append-only' USING ERRCODE = '23514';
END;
$$;
CREATE TRIGGER immutable_case_event BEFORE UPDATE OR DELETE ON case_event
    FOR EACH ROW EXECUTE FUNCTION reject_support_history_change();
CREATE TRIGGER immutable_compliance_hold BEFORE UPDATE OR DELETE ON compliance_hold
    FOR EACH ROW EXECUTE FUNCTION reject_support_history_change();
CREATE TRIGGER immutable_compliance_hold_lift BEFORE UPDATE OR DELETE ON compliance_hold_lift
    FOR EACH ROW EXECUTE FUNCTION reject_support_history_change();

-- A hold wins at commit: new invitations, offers, holds and assignments for a held driver
-- (or the held vehicle) are refused. The driver row is the serialization point: placing a hold
-- locks it FOR UPDATE; these checks lock it FOR SHARE before looking.
CREATE FUNCTION enforce_compliance_hold() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    vehicle uuid;
BEGIN
    IF TG_TABLE_NAME = 'synthetic_assignment_snapshot' THEN
        vehicle := NEW.vehicle_id;
    END IF;
    IF TG_TABLE_NAME = 'reservation' THEN
        IF NEW.status <> 'HELD_TEST' THEN
            RETURN NEW;
        END IF;
    END IF;
    PERFORM 1 FROM driver WHERE id = NEW.driver_id FOR SHARE;
    IF EXISTS (SELECT 1 FROM active_compliance_hold h WHERE h.driver_id = NEW.driver_id
               AND (h.vehicle_id IS NULL OR h.vehicle_id = vehicle)) THEN
        RAISE EXCEPTION 'COMPLIANCE_HOLD' USING ERRCODE = 'RG001';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER compliance_hold_invitation BEFORE INSERT ON invitation
    FOR EACH ROW EXECUTE FUNCTION enforce_compliance_hold();
CREATE TRIGGER compliance_hold_offer BEFORE INSERT ON offer
    FOR EACH ROW EXECUTE FUNCTION enforce_compliance_hold();
CREATE TRIGGER compliance_hold_reservation BEFORE INSERT ON reservation
    FOR EACH ROW EXECUTE FUNCTION enforce_compliance_hold();
CREATE TRIGGER compliance_hold_assignment BEFORE INSERT ON synthetic_assignment_snapshot
    FOR EACH ROW EXECUTE FUNCTION enforce_compliance_hold();

-- Dispatch (#199, migration 006): holds block discovery through Codex's agreed predicate.
-- A NULL vehicle checks driver-wide holds; a concrete vehicle checks driver-wide holds and
-- holds on that vehicle, so a held car doesn't stop dispatch with another eligible car.
CREATE OR REPLACE FUNCTION driver_dispatch_blocked(did uuid, vid uuid)
RETURNS boolean LANGUAGE sql VOLATILE AS $$
    SELECT EXISTS (SELECT 1 FROM active_compliance_hold h WHERE h.driver_id = did
                   AND (h.vehicle_id IS NULL OR h.vehicle_id = vid))
$$;

-- Placing a hold revokes the driver's discovery authority in the same transaction, under the
-- driver row lock that discovery and hold placement both take. A cached Redis entry then
-- carries a stale epoch and is never authorized; the driver must go online again.
CREATE FUNCTION revoke_discovery_on_hold() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM 1 FROM driver WHERE id = NEW.driver_id FOR UPDATE;
    UPDATE driver_discovery SET epoch = epoch + 1, consent_until = NULL, online_until = NULL
        WHERE driver_id = NEW.driver_id;
    RETURN NEW;
END;
$$;
CREATE TRIGGER revoke_discovery_on_hold AFTER INSERT ON compliance_hold
    FOR EACH ROW EXECUTE FUNCTION revoke_discovery_on_hold();
