# Team membership and roles (#137)

Who can work in the co-op admin console, how they join and leave, and what each role may do.
Synthetic data only. Code: `backend/staff_team.py` (lifecycle), `backend/staff_console.py`
(roles, capabilities, the route gate, the audit log), `web/admin.html` (Team and Audit log).

## Roles

Unchanged from the existing console: LEAD, ADMIN, SUPPORT, SAFETY, OPERATIONS, MEMBERSHIP,
TREASURER and AUDITOR, each a bundle of capabilities (Namma Yatri dashboard model).

- **Elevated:** ADMIN (manages the team), TREASURER (decides money) and AUDITOR (independent
  oversight). Granting one needs a second admin's approval.
- **Routine:** SUPPORT, SAFETY, OPERATIONS and MEMBERSHIP apply at once.
- **LEAD:** never granted from the console. The first staff account set up on the server is the
  founding lead. Later staff accounts have **no role** until invited and accepted. Before #137
  every signed-in staff account was a lead, so this is now fail closed.

`GET /admin/permissions` lists every staff route, the capability it needs and the roles that have
that capability. Anything not listed is refused for every role but the lead.

## Membership states

```
ACTIVE ⇄ SUSPENDED → OFFBOARDED (final; rejoining takes a new invitation)
```

A member's capabilities apply only while ACTIVE. A suspended or offboarded member's next staff
request is refused, whatever session they hold. Both states also end their signed-in sessions.
Team rows written before #137 have no status and count as ACTIVE.

## Requests

| Kind | States |
|---|---|
| INVITE | AWAITING_APPROVAL (elevated only) → PENDING_ACCEPT → ACCEPTED; any open state → REVOKED, EXPIRED, REJECTED or DECLINED |
| ROLE_CHANGE (elevated) | AWAITING_APPROVAL → APPLIED, REJECTED, REVOKED or EXPIRED |

Requests are valid for 72 hours.

## Rules and exceptions

| Rule | Refusal |
|---|---|
| Only an ACTIVE member with `staff.manage` invites, approves, revokes, or changes a role or status | 403 |
| Nobody does any of these for themselves | 409 |
| The approver is neither the person who asked nor the person the request is for | 409 |
| Invites go to an existing staff account (set up on the server) that is not on the team | 404 / 409 |
| One open invite, and one open role change, per account | 409 |
| An invite is accepted once, by its own account, before it expires; never while it awaits approval | 409 |
| Expired requests are swept on read and can't be acted on | 409 |
| Changing a member checks `expected_version` | 409 "changed; refresh" |
| A role change applied by approval re-checks that the member hasn't changed since the request | 409 |
| Suspending or offboarding someone with open assigned cases needs `handoff_to`, an ACTIVE member who can work those cases | 409 |
| At least one ACTIVE `staff.manage` holder remains (the lead always counts) | 409 |
| While a safety case or SOS alert is open, at least one ACTIVE member who can decide cases remains | 409 |
| The lead's role and membership change only through the local operator | 409 |
| Offboarding someone revokes the open requests they made | — |
| Team membership never makes anyone a driver. Driver eligibility stays with driver accounts | 403 on driver routes |

**No second admin:** an elevated request then waits and shows that no approver is available.
The operator on the server machine can approve it with `SQLiteMarket.staff_recovery(request_id,
reason)`. That only works while no eligible admin exists, and it's recorded in the audit log as
actor `local-recovery`. Nothing approves silently.

Every write takes `request_id`, so retries are idempotent. Every change goes in the audit log with
actor, actor role, action, target, before, after, reason and time. The log is bounded, read with
`GET /admin/audit-log?action=&actor=&target=&limit=&offset=`, and readable only with `audit.read`.

## Case ownership

`_case_assignments` gives an open case (`safety`, `sos` or `support`) an owner. It's set with
`POST /admin/cases/{kind}/{id}/assign`, which needs `cases.decide`. #137 uses it for hand-offs;
#135 builds the case queue on it.

## Security fix included

Pilot-only staff routes answered before the team gate: the onboarding queue and decisions, the
finance desk, journal, payouts and refunds, support cases, safety restrictions, flight
observations and review-reset. This was harmless while every staff account was a lead, but not
once narrower roles exist. Every signed-in staff request now goes through the gate. The gate
table maps each of these routes to the capability its role description promises (for example,
the finance routes go to TREASURER).

## API

All routes are under the staff console. List routes take `limit` (1–100) and `offset`.

| Route | Needs |
|---|---|
| `GET /admin/team?q=&status=&role=` | any active member |
| `GET /admin/team/candidates` | staff.manage |
| `POST /admin/team/invites {request_id, account, role, reason}` | staff.manage |
| `GET /admin/team/requests?status=OPEN\|…&account=` | staff.manage or audit.read |
| `POST /admin/team/requests/{id}/review {request_id, expected_version, decision: APPROVE\|REJECT, reason}` | staff.manage, independent |
| `POST /admin/team/requests/{id}/revoke {request_id, expected_version, reason}` | staff.manage |
| `POST /admin/team/{id}/status {request_id, expected_version, status, reason, handoff_to?}` | staff.manage |
| `POST /admin/staff/{id}` (existing) | staff.manage; answers **202** with a ROLE_CHANGE request for elevated roles, 200 as before for routine ones |
| `POST /admin/cases/{kind}/{id}/assign {request_id, staff}` | cases.decide |
| `GET /admin/permissions` | any active member |
| `GET /admin/audit-log` | audit.read (the existing `GET /admin/audit` is unchanged) |
| `GET /team/invitations`, `POST /team/invitations/{id}/answer {request_id, expected_version, accept}` | the invited staff account, even before it has a role |

## Relational model for PostgreSQL (#131, not implemented)

Storage stays SQLite JSON maps (`_staff`, `_staff_requests`, `_case_assignments`, `_staff_audit`)
until #131 is approved. The intended tables:

```sql
CREATE TABLE staff_member (
  account_id   text PRIMARY KEY REFERENCES account(id),
  role         text NOT NULL CHECK (role IN ('LEAD','ADMIN','SUPPORT','SAFETY','OPERATIONS','MEMBERSHIP','TREASURER','AUDITOR')),
  status       text NOT NULL CHECK (status IN ('ACTIVE','SUSPENDED','OFFBOARDED')),
  founding     boolean NOT NULL DEFAULT false,
  invited_by   text REFERENCES account(id),
  approved_by  text,                       -- account id or 'local-recovery'
  joined_at    timestamptz, offboarded_at timestamptz,
  reason       text NOT NULL, updated_by text NOT NULL, updated_at timestamptz NOT NULL,
  version      integer NOT NULL           -- optimistic concurrency
);
CREATE UNIQUE INDEX one_founding_lead ON staff_member (founding) WHERE founding;

CREATE TABLE staff_request (
  id uuid PRIMARY KEY, kind text NOT NULL CHECK (kind IN ('INVITE','ROLE_CHANGE')),
  account_id text NOT NULL REFERENCES account(id), role text NOT NULL, from_role text,
  status text NOT NULL, requested_by text NOT NULL, reason text NOT NULL,
  reviewed_by text, review_reason text, member_version integer,
  created_at timestamptz NOT NULL, expires_at timestamptz NOT NULL, decided_at timestamptz,
  version integer NOT NULL,
  CHECK (reviewed_by IS NULL OR (reviewed_by <> requested_by AND reviewed_by <> account_id))
);
-- one open request of each kind per account
CREATE UNIQUE INDEX one_open_request ON staff_request (account_id, kind)
  WHERE status IN ('AWAITING_APPROVAL','PENDING_ACCEPT');

CREATE TABLE case_assignment (
  kind text NOT NULL CHECK (kind IN ('safety','sos','support')), case_id uuid NOT NULL,
  staff_id text NOT NULL REFERENCES staff_member(account_id),
  assigned_by text NOT NULL, assigned_at timestamptz NOT NULL,
  PRIMARY KEY (kind, case_id)
);

CREATE TABLE staff_audit (                 -- append-only: no UPDATE or DELETE grants
  id uuid PRIMARY KEY, at timestamptz NOT NULL, actor text NOT NULL, actor_role text,
  action text NOT NULL, target text, before jsonb, after jsonb, reason text
);
CREATE INDEX staff_audit_by_time ON staff_audit (at DESC);
```

## Not in this change

- No real MFA or identity provider.
- Staff accounts are still created only on the server (`bootstrap_reviewer`); there's no public
  staff sign-up.
- The console stays English-only, as before.
- Case queue screens are #135.
- Base Web controls are #150.
