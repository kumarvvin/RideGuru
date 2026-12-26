-- SPDX-License-Identifier: AGPL-3.0-only
-- #246 post-trip rating and one synthetic tip. Isolated test schema; no money moves.
-- Both are immutable evidence rows written once by the owning passenger of a completed ride.
-- Tips post to their OWN balanced journal view: the fare capture journal (005) is untouched.

CREATE TABLE trip_rating (
    reservation_id uuid PRIMARY KEY REFERENCES trip_completion(reservation_id),
    ride_id uuid NOT NULL UNIQUE,
    rider_id uuid NOT NULL,
    driver_id uuid NOT NULL,
    stars smallint NOT NULL CHECK (stars BETWEEN 1 AND 5),
    -- Fixed tags only: no free text, so no personal data.
    tags text[] NOT NULL DEFAULT '{}' CHECK (cardinality(tags) <= 3 AND tags <@ ARRAY['CLEAN_CAR',
        'SAFE_DRIVING','ON_TIME','HELPFUL_WITH_BAGS','FRIENDLY','EASY_PICKUP']::text[]),
    command_key uuid NOT NULL UNIQUE,
    rated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX trip_rating_driver ON trip_rating(driver_id);

CREATE TABLE trip_tip (
    reservation_id uuid PRIMARY KEY REFERENCES capture_journal(reservation_id),
    ride_id uuid NOT NULL UNIQUE,
    rider_id uuid NOT NULL,
    driver_id uuid NOT NULL,
    basis text NOT NULL CHECK (basis IN ('NONE','AMOUNT','PERCENT_10','PERCENT_15','PERCENT_20')),
    amount_cents bigint NOT NULL CHECK (amount_cents = 0 OR amount_cents BETWEEN 100 AND 5000),
    currency text NOT NULL DEFAULT 'USD' CHECK (currency = 'USD'),
    command_key uuid NOT NULL UNIQUE,
    tipped_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((basis = 'NONE') = (amount_cents = 0))
);
CREATE INDEX trip_tip_driver ON trip_tip(driver_id);

CREATE TRIGGER immutable_trip_rating BEFORE UPDATE OR DELETE ON trip_rating
    FOR EACH ROW EXECUTE FUNCTION reject_snapshot_mutation();
CREATE TRIGGER immutable_trip_tip BEFORE UPDATE OR DELETE ON trip_tip
    FOR EACH ROW EXECUTE FUNCTION reject_snapshot_mutation();

-- The service checks these too; the database refuses any writer that skips them.
CREATE FUNCTION guard_trip_rating() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (SELECT count(DISTINCT t) FROM unnest(NEW.tags) t) <> cardinality(NEW.tags) OR NOT EXISTS (
        SELECT 1 FROM trip_completion c JOIN reservation h ON h.id = c.reservation_id
        JOIN ride r ON r.id = h.ride_id
        WHERE c.reservation_id = NEW.reservation_id AND h.status = 'COMPLETED_TEST'
          AND r.status = 'COMPLETED_TEST' AND r.id = NEW.ride_id AND r.rider_id = NEW.rider_id
          AND h.driver_id = NEW.driver_id AND NEW.rated_at <= c.completed_at + interval '7 days'
          AND NEW.rated_at >= c.completed_at) THEN
        RAISE EXCEPTION 'Rating not allowed' USING ERRCODE = 'RG002';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER guard_trip_rating BEFORE INSERT ON trip_rating
    FOR EACH ROW EXECUTE FUNCTION guard_trip_rating();

CREATE FUNCTION guard_trip_tip() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE fare bigint;
BEGIN
    SELECT j.amount_cents INTO fare FROM capture_journal j
        JOIN test_payment_authorization a ON a.reservation_id = j.reservation_id
        JOIN reservation h ON h.id = j.reservation_id JOIN ride r ON r.id = h.ride_id
        WHERE j.reservation_id = NEW.reservation_id AND a.status = 'CAPTURED_TEST'
          AND h.status = 'COMPLETED_TEST' AND r.status = 'COMPLETED_TEST' AND r.id = NEW.ride_id
          AND r.rider_id = NEW.rider_id AND h.driver_id = NEW.driver_id
          AND NEW.tipped_at >= j.captured_at AND NEW.tipped_at <= j.captured_at + interval '72 hours';
    IF fare IS NULL OR (NEW.basis LIKE 'PERCENT_%' AND NEW.amount_cents <>
            LEAST(5000, round(fare * substr(NEW.basis, 9)::int / 100.0)::bigint)) THEN
        RAISE EXCEPTION 'Tip not allowed' USING ERRCODE = 'RG002';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER guard_trip_tip BEFORE INSERT ON trip_tip
    FOR EACH ROW EXECUTE FUNCTION guard_trip_tip();

-- Balanced test-tip posting: the passenger's synthetic payment is receivable, all of it owed to
-- the driver. Not a payout, settlement or platform revenue. "No tip" rows post nothing.
CREATE VIEW tip_journal_entry AS
    SELECT reservation_id, driver_id, currency, 'PROCESSOR_RECEIVABLE'::text AS account,
           'DEBIT'::text AS side, amount_cents AS cents, tipped_at FROM trip_tip WHERE amount_cents > 0
    UNION ALL
    SELECT reservation_id, driver_id, currency, 'DRIVER_TIPS_PAYABLE_TEST'::text AS account,
           'CREDIT'::text AS side, amount_cents AS cents, tipped_at FROM trip_tip WHERE amount_cents > 0;
