# Protected PostgreSQL driver statement (#235)

The internal statement reads completed reservations for the driver linked to
the current pilot session. Each call takes one read-only PostgreSQL snapshot.
The report defaults to the existing finance policy of the last 30 Houston
calendar days. A caller can give an inclusive date range and a keyset cursor
for the next page. Period totals cover the whole selected period.

The locked reservation fare and the gross test capture are separate values.
The statement uses the same reservation-linked capture evidence as the driver
dashboard. It identifies capture due, expired authorization, capture exception
and unavailable evidence separately. A past released or canceled reservation
does not supply money evidence for the later completed reservation of the same
ride. The test journal credits unallocated ride funds. Net income and settlement
amounts remain unavailable because the current journal has no such postings.

The statement exposes no staff-only review data, rider identity, authorization
references or capture references. Existing driver dashboard callers retain
their response contract. It adds no ledger write and nothing is deployed.

## Protected transport and driver UI

The protected action is `POST /pg-preview/driver_statement`, with a driver
session and the fields `from` and `to` (inclusive Houston days as
`YYYY-MM-DD`, or null), `limit` (1–20) and `before` (the previous page's
`next`). It calls `driver_statement` unchanged:

- A rider or staff session is refused with 403.
- A bad or reversed period returns `INVALID_PERIOD`.
- Another driver's rides never appear.

The **Earnings statement** card on `/driver` shows the period and these figures:

| Figure | Source |
|---|---|
| Booked fares (gross) | `totals.fare_cents`: locked reservation fares of completed rides. |
| Captured (test) | `totals.captured_gross_cents`: journal-backed test captures only. |
| Not yet captured | Booked fares minus captured. |
| Deductions | "Not recorded": no deduction postings exist. |
| Net | "Unavailable" while `net_cents` is null. |
| Settlement | "No payout recorded" while `settled_cents` is null. |

Each ride is listed with its payment state in words, for example
"captured (test)", "capture pending", "authorization expired, not captured",
"capture exception, under review" or "payment evidence unavailable".

Nothing on the card is inferred or estimated, and no payout is implied.
`e2e_pg_driver_statement.py` checks it on PG16, Redis 7 and Chromium, at
desktop width and at 390px.
