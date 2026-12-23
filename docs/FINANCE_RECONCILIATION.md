# Finance reconciliation (#136)

Staff money views now come from one place. `backend/finance_reconcile.py` turns each completed ride into one
**money row**. Every staff view reads those rows: the overview tiles, the Money section's totals and by-driver
table, the rides list, the exceptions and the CSV. The views therefore agree with each other, and with the
driver's statement (#110) and wallet. The module is read-only and moves no money. Synthetic data only.

## What was wrong (reproduced on main 7fc057e)

| View | Before | After |
|---|---|---|
| `/admin/people`, quick demo | A completed but **unpaid** $83.75 ride showed `payout_cents: 7356`, while the driver's statement said 0 paid and 1 pending. | Per-driver money moved to `/admin/finance/drivers`, which splits earned (collected), not collected yet, owed to the driver and paid out. |
| `/admin/overview` money, signed in | All zeros, even with an $83.73 payment captured, because it read only the quick demo's fields. | It reads the payment records, so collected shows $83.73 and owed to drivers shows $75.00, which matches the wallet. |
| Overview money | All-time totals, with no date range, currency or time zone stated. | The last 30 days by Houston day, in US dollars, stated on the page. |

## One row per completed ride

All amounts are integer US cents.
- **Identity:** `ride_id`, `booking_ref`, `driver`, `rider`, `completed_at`, and `day`, the Houston completion date.
- **Source:** `source` is `DEMO_COLLECTION` (the quick demo, `payment_choice`) or `PAYMENT_RECORD` (signed in,
  `pilot_finance` with its journal). `collection` is `IN_APP` or `DIRECT`.
- **What was charged:** `fare_cents`, `charges_cents`, `extras_cents` (waiting and tolls),
  `extras_card_cost_cents`, `rider_total_cents`, `tip_cents` and `tip_state`.
- **What happened to the money:** `card_fee_cents`, `collected_in_app_cents`, `collected_direct_cents`,
  `receivable_cents` and `refunded_cents`.
- **The driver's share:** `driver_earned_cents` (on collected trips), `driver_receivable_cents` (not collected
  yet), `driver_payable_cents` (owed and not paid out) and `driver_paid_out_cents`.
- **The co-op:** `owed_to_coop_cents`, owed by drivers who were paid directly.
- **Two states:** where the rider's money is (`payment_state`) and where the driver's share is (`payout_state`).
- `exceptions`: codes for anything that doesn't reconcile.

| payment_state | Meaning |
|---|---|
| DUE / REQUESTED | Completed but not paid yet (in the app). Counted as receivable, never as collected. |
| COLLECTED / CAPTURED | Paid in the app (simulated). |
| DIRECT_UNCONFIRMED / DIRECT_CONFIRMED | Paid straight to the driver: not confirmed yet, or confirmed by the driver. |
| AUTHORIZED | Signed in: authorized but not captured. This raises an exception. |
| REFUNDED / VOIDED | Given back, or the authorization was cancelled. |
| NO_PAYMENT_RECORD | Signed in: a completed ride with no payment. This raises an exception. |

| payout_state | Meaning |
|---|---|
| NOT_DUE | Nothing is owed to the driver yet. |
| PAYABLE | Collected, owed to the driver, and not paid out. |
| HELD | Owed, but on hold while a refund request is reviewed. |
| PAID_OUT | A simulated payout entry is posted. |
| REVERSED | Refunded, so nothing is owed. |
| NOT_TRACKED | The quick demo has no payout step, so the amount is unknown. Payable and paid-out totals are `null`, never a made-up 0. |
| DIRECT | The driver already holds the money. |

## Exceptions

Exceptions are computed from the records each time and are not stored:

| Code | Severity | Raised when |
|---|---|---|
| NO_PAYMENT_RECORD | High | A completed signed-in ride has no payment. |
| NOT_CAPTURED | High | A completed ride's payment is only authorized. |
| CAPTURE_ENTRY_MISSING | High | The payment is captured but has no capture entry in the journal. |
| CAPTURE_ENTRY_MISMATCH | High | The capture entry's processor-clearing debit or driver-payable credit differs from the payment record. |
| PAYOUT_ENTRY_MISSING | High | The payout is marked paid but has no payout entry. |
| REFUND_ENTRY_MISSING | High | The payment is refunded but has no refund entry. |
| UNBALANCED_ENTRY | High | A journal entry for the ride doesn't balance. |
| QUOTE_CHANGED | High | The payment's fare differs from the fare locked on the ride. |
| REFUND_REVIEW_PENDING | Medium | A refund request is open, so the payout is held. |
| UNPAID_AFTER_24H | Medium | An in-app fare is unpaid a day after the ride. |
| DIRECT_UNCONFIRMED_AFTER_24H | Medium | A direct payment is unconfirmed a day after the ride. |

Staff with `finance.decide` (Treasurer, Lead) can **review** an exception:
- **Acknowledge** or **Explain** it, with a reason code and an optional note. A note can be up to 280 characters,
  and emails and phone-like numbers are removed.
- Explaining needs a finding, so "Looking into it" is refused.
- Each review needs a request id and the expected version. It is audited (`finance.review`) and stores the money
  evidence it saw.
- A review **never changes an amount, a state or the journal**. When the underlying records are fixed, the
  exception goes away.
- The existing simulated payout and refund decisions (`/finance/{id}/payout|refund`) are unchanged.

## API (staff, `/admin`)

| Route | Capability | Notes |
|---|---|---|
| `GET /admin/finance/summary?from&to` | finance.read | Totals; counts by payment and payout state; open exceptions; open finance cases from #135; definitions. |
| `GET /admin/finance/rides?from&to&payment_state&payout_state&collection&driver&q&limit&offset` | finance.read | Rows, a total and totals for the filter. `q` is an `RB-` reference. Pages of up to 100; offset up to 5000. |
| `GET /admin/finance/drivers?from&to` | finance.read | Per-driver totals. |
| `GET /admin/finance/exceptions?from&to&code&status&limit&offset` | finance.read | Exceptions with any review, counts, and `can_review`. |
| `GET /admin/finance/export?from&to&…` | finance.read | `{filename, rows, csv}`. Scoped to references, days, states, cents and staff-visible ids; no addresses, names or contact details. Formula-safe: cells starting with `= + - @` get a leading apostrophe. |
| `POST /admin/finance/exceptions/{code}/{ride_id}/review` | finance.decide | `{request_id, expected_version, disposition, reason, note}` |

Notes that apply to all routes:
- `from` and `to` are Houston days and inclusive. The default is the last 30 days, and the most is 366.
- Rides are placed in a period by the day they were completed.
- Live rides and rides moved to history are combined, and no ride is counted twice.
- If history can't be read, `complete` is `false` and the totals say so; they are never quietly zero.

Reports are GET-only and change nothing; a test checks that events, the audit log and reviews are untouched.

## Who sees what

- The Money section needs `finance.read`: Admin, Treasurer, Auditor and Lead.
- Support keeps `payments.read`, which shows the payment chip on a ride and the overview tiles, but cannot open
  Money.
- Reviewing an exception needs `finance.decide`.
- `/admin/people` no longer carries per-driver money.

## Fixed along the way

- **Staff actions pinned rides.** A ride a staff member had paid out, refunded or reviewed could never move to
  history: the staff audit log mentions the ride, and that kept it live. The audit log and finance reviews are now
  logs that stay live on their own (`LIVE_LOGS` in `community_store.py`) and don't pin rides. The audit entries
  stay readable after archiving, and a test checks this.

## PostgreSQL later (#131)

The money row is a view over:
- rides, with an index on (status, completed_day, driver);
- payments, keyed by ride;
- journal entries, keyed by ride and kind;
- refund requests.

Reviews would get their own `finance_reviews` table keyed by (code, ride_id), with a version. SQLite reads the same
data from the archive index `archive_days`.

## Not in this change

- Partial refunds: the simulator supports only full refunds before payout. The code doesn't fabricate partial ones.
- Real settlement, bank accounts, payment providers or a fee or tariff change.
- Payouts on the quick demo server. It has no payout step; it reports them as unknown.
- The admin API in the OpenAPI contract, the same as #134 and #135.
