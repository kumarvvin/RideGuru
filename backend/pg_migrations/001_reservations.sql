-- SPDX-License-Identifier: AGPL-3.0-only
-- Isolated synthetic P1a storage; no payment or live booking authorization.
CREATE EXTENSION IF NOT EXISTS btree_gist WITH SCHEMA public;

CREATE TABLE rider (
    id uuid PRIMARY KEY
);

CREATE TABLE driver (
    id uuid PRIMARY KEY,
    eligible boolean NOT NULL DEFAULT false,
    verified_until timestamptz NOT NULL,
    available_from timestamptz NOT NULL,
    available_until timestamptz NOT NULL,
    seat_capacity smallint NOT NULL CHECK (seat_capacity BETWEEN 1 AND 6),
    CHECK (available_from < available_until)
);

CREATE TABLE ride (
    id uuid PRIMARY KEY,
    rider_id uuid NOT NULL REFERENCES rider(id),
    service_type text NOT NULL CHECK (service_type = 'AIRPORT_TRANSFER'),
    window_start timestamptz NOT NULL,
    window_end timestamptz NOT NULL,
    seats smallint NOT NULL CHECK (seats BETWEEN 1 AND 6),
    status text NOT NULL DEFAULT 'REQUESTED'
        CHECK (status IN ('REQUESTED', 'RESERVED_TEST', 'CANCELED')),
    version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (window_start < window_end),
    UNIQUE (id, window_start, window_end)
);
CREATE INDEX ride_rider_history ON ride (rider_id, created_at DESC, id DESC);
CREATE INDEX ride_open_schedule ON ride (window_start, id) WHERE status = 'REQUESTED';

-- Invites are issued by the trusted dispatch layer, not by caller input.
CREATE TABLE invitation (
    ride_id uuid NOT NULL REFERENCES ride(id),
    ride_version bigint NOT NULL CHECK (ride_version > 0),
    driver_id uuid NOT NULL REFERENCES driver(id),
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (ride_id, ride_version, driver_id)
);
CREATE INDEX invite_driver ON invitation (driver_id, expires_at);

CREATE TABLE offer (
    id uuid PRIMARY KEY,
    ride_id uuid NOT NULL,
    ride_version bigint NOT NULL,
    driver_id uuid NOT NULL,
    fare_cents bigint NOT NULL CHECK (fare_cents BETWEEN 1 AND 1000000),
    currency text NOT NULL DEFAULT 'USD' CHECK (currency = 'USD'),
    expires_at timestamptz NOT NULL,
    FOREIGN KEY (ride_id, ride_version, driver_id)
        REFERENCES invitation (ride_id, ride_version, driver_id),
    UNIQUE (ride_id, ride_version, driver_id),
    UNIQUE (id, ride_id, driver_id, ride_version, fare_cents)
);
CREATE INDEX offer_ride ON offer (ride_id, ride_version, expires_at);

CREATE TABLE reservation (
    id uuid PRIMARY KEY,
    ride_id uuid NOT NULL REFERENCES ride(id),
    offer_id uuid NOT NULL UNIQUE,
    driver_id uuid NOT NULL REFERENCES driver(id),
    ride_version bigint NOT NULL CHECK (ride_version > 0),
    fare_cents bigint NOT NULL CHECK (fare_cents BETWEEN 1 AND 1000000),
    window_start timestamptz NOT NULL,
    window_end timestamptz NOT NULL,
    status text NOT NULL CHECK (status IN ('HELD_TEST', 'RELEASED', 'CANCELED')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    closed_at timestamptz,
    CHECK (window_start < window_end),
    CHECK ((status = 'HELD_TEST') = (closed_at IS NULL)),
    FOREIGN KEY (ride_id, window_start, window_end)
        REFERENCES ride(id, window_start, window_end),
    FOREIGN KEY (offer_id, ride_id, driver_id, ride_version, fare_cents)
        REFERENCES offer (id, ride_id, driver_id, ride_version, fare_cents),
    EXCLUDE USING gist (driver_id WITH =, tstzrange(window_start, window_end, '[)') WITH &&)
        WHERE (status = 'HELD_TEST')
);
CREATE UNIQUE INDEX reservation_one_active_ride ON reservation (ride_id) WHERE status = 'HELD_TEST';
CREATE INDEX reservation_driver_history ON reservation (driver_id, created_at DESC);

CREATE TABLE command_receipt (
    actor_id uuid NOT NULL,
    command text NOT NULL CHECK (command IN ('request', 'offer', 'reserve', 'release', 'cancel')),
    idempotency_key uuid NOT NULL,
    payload_sha256 text NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    response jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (actor_id, command, idempotency_key)
);
CREATE TABLE audit_event (
    id uuid PRIMARY KEY,
    ride_id uuid NOT NULL REFERENCES ride(id),
    ride_version bigint NOT NULL,
    actor_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('REQUESTED', 'OFFERED', 'RESERVED_TEST', 'RELEASED', 'CANCELED')),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX audit_by_ride ON audit_event (ride_id, occurred_at, id);
CREATE TABLE outbox (
    event_id uuid PRIMARY KEY REFERENCES audit_event(id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    delivered_at timestamptz
);
CREATE INDEX outbox_pending ON outbox (created_at, event_id) WHERE delivered_at IS NULL;
