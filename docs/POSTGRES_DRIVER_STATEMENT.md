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
their response contract. This validation slice adds no HTTP action, new
ledger write, deployment or client changes. The protected transport and final
finance parity require integration after the approved dependencies.
