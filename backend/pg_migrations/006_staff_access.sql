-- SPDX-License-Identifier: AGPL-3.0-only
-- #190 staff access (Claude). Agreed number is 007, after Codex's 005 (#181) and 006 (#186);
-- it is renamed before review. Synthetic test schemas only; no production staff or credentials.
-- Reuses pilot_principal/pilot_session (002): a staff account is a principal with no rider or driver.
ALTER TABLE pilot_principal DROP CONSTRAINT pilot_principal_role_check;
ALTER TABLE pilot_principal ADD CONSTRAINT pilot_principal_role_check
    CHECK (role IN ('passenger', 'driver', 'staff'));
ALTER TABLE pilot_principal DROP CONSTRAINT pilot_principal_check;
ALTER TABLE pilot_principal ADD CONSTRAINT pilot_principal_check CHECK (
    (role = 'passenger' AND rider_id IS NOT NULL AND driver_id IS NULL)
    OR (role = 'driver' AND driver_id IS NOT NULL AND rider_id IS NULL)
    OR (role = 'staff' AND rider_id IS NULL AND driver_id IS NULL));
ALTER TABLE pilot_principal ADD CONSTRAINT pilot_principal_id_role UNIQUE (id, role);

-- Membership: one row per staff account on the team. REMOVED is final.
CREATE TABLE staff_member (
    principal_id uuid PRIMARY KEY,
    principal_role text NOT NULL DEFAULT 'staff' CHECK (principal_role = 'staff'),
    status text NOT NULL CHECK (status IN ('INVITED', 'ACTIVE', 'SUSPENDED', 'REMOVED')),
    version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (principal_id, principal_role) REFERENCES pilot_principal (id, role)
);
CREATE INDEX staff_member_status ON staff_member (status, principal_id);

-- Role history: one open grant per member; a change ends the old row, never edits it.
CREATE TABLE staff_role_grant (
    id uuid PRIMARY KEY,
    principal_id uuid NOT NULL REFERENCES staff_member (principal_id),
    role text NOT NULL CHECK (role IN
        ('LEAD', 'ADMIN', 'SUPPORT', 'SAFETY', 'OPERATIONS', 'MEMBERSHIP', 'TREASURER', 'AUDITOR')),
    granted_by uuid REFERENCES staff_member (principal_id),      -- NULL: trusted server setup
    approved_by uuid REFERENCES staff_member (principal_id),     -- second admin for elevated roles
    granted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz,
    ended_at timestamptz,
    CHECK (granted_by IS NULL OR granted_by <> principal_id),
    CHECK (approved_by IS NULL OR (approved_by <> principal_id AND approved_by IS DISTINCT FROM granted_by)),
    CHECK (expires_at IS NULL OR expires_at > granted_at),
    CHECK (ended_at IS NULL OR ended_at >= granted_at)
);
CREATE UNIQUE INDEX staff_one_open_grant ON staff_role_grant (principal_id) WHERE ended_at IS NULL;

-- Invitations and elevated role changes that wait for a second admin or for the invitee.
CREATE TABLE staff_request (
    id uuid PRIMARY KEY,
    kind text NOT NULL CHECK (kind IN ('INVITE', 'ROLE_CHANGE')),
    principal_id uuid NOT NULL REFERENCES staff_member (principal_id),
    role text NOT NULL CHECK (role IN ('ADMIN', 'SUPPORT', 'SAFETY', 'OPERATIONS', 'MEMBERSHIP', 'TREASURER', 'AUDITOR')),
    status text NOT NULL CHECK (status IN
        ('AWAITING_APPROVAL', 'PENDING_ACCEPT', 'ACCEPTED', 'APPLIED', 'REJECTED', 'DECLINED', 'EXPIRED')),
    requested_by uuid NOT NULL REFERENCES staff_member (principal_id),
    reason text NOT NULL CHECK (length(reason) BETWEEN 3 AND 280),
    reviewed_by uuid REFERENCES staff_member (principal_id),
    version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    decided_at timestamptz,
    CHECK (requested_by <> principal_id),
    CHECK (reviewed_by IS NULL OR (reviewed_by <> requested_by AND reviewed_by <> principal_id)),
    CHECK (expires_at > created_at)
);
CREATE UNIQUE INDEX staff_one_open_request ON staff_request (principal_id)
    WHERE status IN ('AWAITING_APPROVAL', 'PENDING_ACCEPT');

-- Append-only staff audit; actor NULL means trusted server setup.
CREATE TABLE staff_audit (
    id uuid PRIMARY KEY,
    actor_id uuid REFERENCES staff_member (principal_id),
    action text NOT NULL CHECK (action ~ '^staff\.[a-z_]+$'),
    target_id uuid NOT NULL,
    before jsonb,
    after jsonb,
    reason text NOT NULL CHECK (length(reason) BETWEEN 3 AND 280),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX staff_audit_by_time ON staff_audit (occurred_at DESC, id DESC);
CREATE INDEX staff_audit_by_target ON staff_audit (target_id, occurred_at DESC);
CREATE FUNCTION reject_staff_audit_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Staff audit is append-only' USING ERRCODE = '23514';
END;
$$;
CREATE TRIGGER immutable_staff_audit BEFORE UPDATE OR DELETE ON staff_audit
    FOR EACH ROW EXECUTE FUNCTION reject_staff_audit_change();

-- Idempotency for staff commands, separate from the ride command_receipt (Codex's).
CREATE TABLE staff_command_receipt (
    actor_id uuid NOT NULL,
    command text NOT NULL CHECK (command ~ '^[a-z_]+$'),
    idempotency_key uuid NOT NULL,
    payload_sha256 text NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    response jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (actor_id, command, idempotency_key)
);
