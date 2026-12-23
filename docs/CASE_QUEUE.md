# Support and safety case queue (#135)

One queue in the team console (**Cases**) for the three kinds of case RideGuru already has:

| Kind | Record | Opened by | Decided at (unchanged) |
|---|---|---|---|
| `safety` | safety report (`_cases`) | rider or driver, or support escalating a help request | `/safety-cases/{id}/decision` |
| `sos` | SOS alert (`_sos_alerts`, #90) | rider or driver during a ride | `/sos-alerts/{id}/close` |
| `support` | help request (`_support_cases`, signed-in only) | rider or driver after a ride | `/support-cases/{id}/decision` |

The case records and their decision rules are not changed. The queue adds the work around them, kept in
`_case_work` (one row per `kind:id`). The owner is still `_case_assignments` (#137). Everything is synthetic test
data. SOS here is not an emergency service: riders and drivers are told to call 911, and messages to them are
simulated.

## Data

`_case_work["kind:id"]` holds:
- `version`: starts at 0 and goes up with each queue action;
- `priority`: set only when it is overridden;
- `escalation`: `SAFETY` or `FINANCE`, with `escalated_at`;
- `linked`: the other case's `kind:id`;
- `waiting`: whether the case is waiting on the reporter;
- `notes`: up to 20 staff-only notes of at most 280 characters, with emails and phone-like numbers removed;
- `messages`: up to 30 entries, which are RideGuru templates or the reporter's fixed replies.

PostgreSQL (#131) would give this a `case_work` table keyed on (kind, case_id), plus child tables for notes and
messages and an index on (escalation, waiting). SQLite stores it as one bucket, the same way as the other buckets.

## Rules

- **Category and priority.** SOS, emergency, harassment and unsafe driving are **P1**, due in 1 hour.
  Identity mismatch, other safety, payment and lost or found items are **P2**, due in 24 hours. Everything else
  is **P3**, due in 72 hours. The due time counts from when the case was opened, so a given clock always gives the
  same due time. Changing the priority needs a reason and is audited.
- **Overdue cases** are flagged and sorted first. **Nothing closes on a deadline.**
- **Queue state** is exclusive and checked in this order:
  1. RESOLVED: the case is closed, withdrawn or the SOS is over.
  2. WAITING: waiting on the reporter.
  3. ESCALATED.
  4. ASSIGNED.
  5. UNASSIGNED.

  Tab counts ignore the state filter, so the tabs always add up to the total for the other filters.
- **Claim.** When two staff claim the same case, one wins and the other gets `409 Already claimed by …`. A stale
  `expected_version` also gets 409.
- **Handoff and release** need a reason. A handoff goes only to an active colleague who can work the case.
- **Who works what:**
  - safety reports and SOS need `cases.decide`;
  - help requests need the new `support.decide` capability, held by Support, Safety and Lead;
  - help requests escalated to **safety** need `cases.decide`;
  - help requests escalated to **finance** need `finance.decide`. Finance sees only those cases.
  - The existing decision endpoints apply the same rule, so ordinary support cannot decide a case it escalated.
  - Roles without `cases.read` cannot open the queue, except Treasurer for finance escalations.
  - Staff who can read a safety report but not decide it don't see the reporter or the staff notes.
- **Escalation** applies only to an unescalated help request:
  - **Safety** opens a linked safety report in the existing review. Signed in, it gets the same driver link as a
    report from the rider, so the existing precautionary guard applies.
  - **Finance** is for payment and booking cases only.
  - Escalation clears the owner so the specialist team can claim the case, and support cannot undo it.
  - **No sanction is automatic.**
- **Reporter actions** follow #18 and #21 and use the existing endpoints:
  - A help request can be withdrawn while it is open.
  - It can be reopened once after it is resolved, and once after it is withdrawn.
  - Safety reports and SOS alerts are closed only by staff.
- **Audit.** Every queue action has a request id and is written to the staff audit log with before, after and
  reason. A replay with the same request id returns the first result and writes no second entry. A case's history
  is that log plus what the rider or driver did.

## API

Staff (`/admin`, the console):

- `GET /admin/case-queue` takes the filters:
  - `state`: UNASSIGNED | ASSIGNED | WAITING | ESCALATED | RESOLVED;
  - `kind`: safety | sos | support;
  - `category`: SOS | SAFETY | MISMATCH | LOST_ITEM | PAYMENT | BOOKING | SERVICE;
  - `priority`: P1 | P2 | P3;
  - `assignee`: me | none | a staff id;
  - `overdue=1`;
  - `q`: a `CS-XXXXXXXX` case reference or a `RB-XXXXXXXX` booking reference;
  - `limit`: 1–100;
  - `offset`: 0–5000.

  It returns `items`, `total`, `counts`, `overdue` and `as_of`. Cases of rides moved to history are included.
- `GET /admin/case-queue/{kind}/{id}` returns the case, its messages, its notes (if you may see them), its history,
  `can_work` and `allowed_actions`. The allowed actions include the existing decision endpoint with the case's own
  version.
- `POST /admin/case-queue/{kind}/{id}/{action}` with `request_id`, `expected_version` and:
  - `claim`;
  - `release` with `reason`;
  - `handoff` with `staff` and `reason`;
  - `escalate` with `to` and `reason`;
  - `message` with `template` and `wait`;
  - `note` with `text`;
  - `priority` with `priority` and `reason`.

Riders and drivers (in the app contract, `docs/api/app-openapi.json`):

- `GET /my-cases` returns your cases. Each has:
  - the case reference and booking reference;
  - a plain status: RECEIVED, IN_REVIEW, WAITING_ON_YOU, WITH_SAFETY_TEAM, WITH_FINANCE_TEAM or CLOSED;
  - the next step;
  - RideGuru's messages;
  - the closure reason in words;
  - fixed reply options and the withdraw or reopen action, when allowed.

  It never includes staff notes, staff names or the other person's details. A safety report opened by escalation
  is shown through the help request it came from, so the reporter sees one case.
- `POST /my-cases/{id}/reply` with `kind` and `reply` (STILL_NEED_HELP | NO_LONGER_NEEDED). This clears waiting.
- Signed in, a RideGuru message or a closure puts a `CASE_UPDATE` notice in the inbox.

## Screens

- **Team console › Cases** has:
  - tabs with counts;
  - filters by reference, type, category, priority, owner and overdue only;
  - a pager;
  - a panel with the actions, messages, staff notes and history.

  It is available in English and Spanish.
- **Web app and phone app › Account › Help requests** list your cases, with reply, withdraw and reopen. They are
  available in English and Spanish.

## Fixed along the way

- `_case_open` (#137 handoff on suspension) looked for SOS status `OPEN`, but alerts use `ACTIVE`. Open SOS
  alerts were not handed back when someone was suspended.

## Not in this change

- Free-text messages to riders and drivers. Staff choose from templates so nothing unreviewed reaches a person.
- Messages by email or SMS. They show in the app and the inbox only.
- A finance decision flow beyond the existing support resolution. That is #136.
- The admin API is not in the OpenAPI contract yet, the same as #134.
