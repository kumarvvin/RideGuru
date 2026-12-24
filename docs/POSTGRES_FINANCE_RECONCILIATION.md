# PostgreSQL finance reconciliation (#192)

This is the #136 money view for staff, computed from Codex's PostgreSQL records for ride completion and capture (#181). It is read only and adds **no ledger**. Code: `backend/postgres_finance_reconcile.py`. Migration: `007_finance_review.sql`, which holds reviews only. Its agreed final number is 010 (#54); it takes the next free number in merge order, because `migrate()` needs contiguous files.

## Where each number comes from

One row per completed reservation, read in a single snapshot from:

| Field | Source |
|---|---|
| `fare_cents` | `reservation.fare_cents`, the fare locked when the rider accepted |
| `offer_fare_cents` | `offer.fare_cents` |
| `authorized_cents`, `authorization_status`, `authorization_valid_until` | `test_payment_authorization` (004/005) |
| `completed_at`, `day` | `trip_completion.completed_at` (otherwise `reservation.closed_at`), as a Houston day |
| `collected_cents` | the `PROCESSOR_RECEIVABLE` debit in `capture_journal_entry`; **only the journal counts** |
| `unallocated_cents` | the `UNALLOCATED_RIDE_FUNDS` credit (driver payouts aren't modelled in PostgreSQL yet) |
| `receivable_cents` | the fare of a completed ride that has no capture entry |

**How totals stay honest**

- Totals are the sums of the rows. The summary also adds up the journal for the same days with its own query, and reports `agrees_with_journal`.
- A ride that is completed but not captured is never counted as collected.
- An authorization that expired before capture shows as `AUTHORIZATION_EXPIRED`: an exception, never a success.

## Exceptions (computed, never stored)

The #136 codes `NO_PAYMENT_RECORD`, `NOT_CAPTURED`, `CAPTURE_ENTRY_MISSING`, `CAPTURE_ENTRY_MISMATCH`, `UNBALANCED_ENTRY` and `QUOTE_CHANGED` keep their meaning. The PostgreSQL-only codes:

- `AUTHORIZATION_EXPIRED`: the authorization ran out before capture.
- `CAPTURE_EXCEPTION`: the capture failed and is waiting for someone.
- `CAPTURE_OBLIGATION_MISSING`: the ride is completed, but the authorization isn't marked for capture (or the journal has an entry the authorization doesn't).
- `COMPLETION_MISSING`: the reservation says completed, but there is no completion row.

Codex's triggers prevent most of these. They are here to catch a bad writer or tampering. The tests make that tampering directly as a test superuser and check that each one is detected.

## Reviews

- **Permission:** `finance.decide` (Treasurer, Lead). Reads need `finance.read` (Treasurer, Admin, Auditor, Lead).
- **What a review is:** an append-only `finance_exception_review` row, keyed by the exception code, the reservation, a SHA-256 of the evidence and a sequence number.
- **Version:** the expected version is the latest sequence number. If two reviewers submit at the same version, exactly one review is written; the other gets `STALE_VERSION`.
- **Retries:** reviews are idempotent through `staff_command_receipt`. Each one writes one `staff_audit` row (`staff.finance_review`).
- **Money:** a review never changes a financial row; a test proves it.
- **Changed evidence:** if the evidence changes (say the ride is captured, or the authorization is changed), the old review no longer applies. A cleared exception can't be reviewed.

## Safety

- **Single snapshot:** reports run in one REPEATABLE READ transaction, made READ ONLY right after the caller check. A capture committed while a report runs is wholly outside it, and any write is refused by the database (`READ_ONLY`).
- **Missing tables:** if any source table or view is missing, the module refuses with `FINANCE_SOURCE_MISSING` instead of building a report from part of the records.
- **Size limit:** a report holds at most 5,000 rows. Past that it says `complete: false` and doesn't claim to agree with the journal.
- **CSV:** formula-safe, with references, days, states, cents and driver ids only. No rider ids, names or places.

Synthetic test schemas (`rg_test_*`) only. Not wired into a server yet; the console reads this once #202 provides the PostgreSQL runtime.
