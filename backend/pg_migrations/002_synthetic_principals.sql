-- SPDX-License-Identifier: AGPL-3.0-only
-- Synthetic authenticated identities; no production users or provider credentials.
CREATE TABLE pilot_principal (
    id uuid PRIMARY KEY,
    username text NOT NULL UNIQUE CHECK (username ~ '^[a-z][a-z0-9_-]{2,31}$'),
    role text NOT NULL CHECK (role IN ('passenger', 'driver')),
    rider_id uuid UNIQUE REFERENCES rider(id),
    driver_id uuid UNIQUE REFERENCES driver(id),
    salt text NOT NULL CHECK (salt ~ '^[0-9a-f]{32}$'),
    password_hash text NOT NULL CHECK (password_hash ~ '^[0-9a-f]{64}$'),
    disabled boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (
        (role = 'passenger' AND rider_id IS NOT NULL AND driver_id IS NULL)
        OR (role = 'driver' AND driver_id IS NOT NULL AND rider_id IS NULL)
    )
);
CREATE TABLE pilot_session (
    digest text PRIMARY KEY CHECK (digest ~ '^[0-9a-f]{64}$'),
    principal_id uuid NOT NULL UNIQUE REFERENCES pilot_principal(id) ON DELETE CASCADE,
    issued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    CHECK (expires_at > issued_at)
);
CREATE INDEX pilot_session_expiry ON pilot_session (expires_at);
