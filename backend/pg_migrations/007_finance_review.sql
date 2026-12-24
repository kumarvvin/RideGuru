-- SPDX-License-Identifier: AGPL-3.0-only
-- #192: finance staff's reviews of reconciliation exceptions. Agreed final number 010 (#54);
-- it takes the next free number in merge order because migrate() needs contiguous files.
--
-- No money is stored here. The money rows are computed from Codex's records (reservation,
-- offer, test_payment_authorization, trip_completion, capture_journal and
-- capture_journal_entry); a review only records what staff found for one exception, on the
-- evidence it was raised with. When the evidence changes, the review no longer applies.
CREATE TABLE finance_exception_review (
    id uuid PRIMARY KEY,
    exception_code text NOT NULL CHECK (exception_code ~ '^[A-Z_]{3,40}$'),
    reservation_id uuid NOT NULL REFERENCES reservation (id),
    evidence_sha256 text NOT NULL CHECK (evidence_sha256 ~ '^[0-9a-f]{64}$'),
    seq integer NOT NULL CHECK (seq BETWEEN 1 AND 1000),
    disposition text NOT NULL CHECK (disposition IN ('ACKNOWLEDGE', 'EXPLAIN')),
    reason_code text NOT NULL CHECK (reason_code IN ('LOOKING_INTO_IT', 'TIMING_DIFFERENCE',
        'SIMULATOR_LIMIT', 'TEST_DATA', 'FOLLOW_UP_RIDER', 'FOLLOW_UP_DRIVER', 'DUPLICATE_OF_ANOTHER')),
    note text CHECK (note IS NULL OR length(note) BETWEEN 1 AND 280),
    reviewed_by uuid NOT NULL REFERENCES staff_member (principal_id),
    reviewed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    -- Explaining needs a finding, not "still looking".
    CHECK (NOT (disposition = 'EXPLAIN' AND reason_code = 'LOOKING_INTO_IT')),
    -- The expected version: two reviewers who both saw version N can't both write N+1.
    UNIQUE (exception_code, reservation_id, evidence_sha256, seq)
);
CREATE INDEX finance_review_latest
    ON finance_exception_review (reservation_id, exception_code, evidence_sha256, seq DESC);

CREATE FUNCTION reject_finance_review_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Finance reviews are append-only' USING ERRCODE = '23514';
END;
$$;
CREATE TRIGGER immutable_finance_exception_review BEFORE UPDATE OR DELETE ON finance_exception_review
    FOR EACH ROW EXECUTE FUNCTION reject_finance_review_change();
