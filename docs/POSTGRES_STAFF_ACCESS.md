<!-- SPDX-License-Identifier: AGPL-3.0-only -->
# PostgreSQL staff sign-in, roles and team membership (#190)

The #137 team lifecycle runs on PostgreSQL in `backend/postgres_staff_access.py`, with one migration. The SQLite
demo and pilot keep their own `staff_team.py` and are unchanged. No HTTP route or UI uses the PostgreSQL version
yet.

## Reused, not duplicated

| Need | Reused |
|---|---|
| Accounts | Codex's `pilot_principal` (002), widened to `role = 'staff'`. A staff account has no rider or driver. |
| Sign-in and sessions | Codex's `login` and `logout`: the digest-only `pilot_session`, one session per account, 8 hours. Disabled accounts are refused at sign-in. |
| Session check and lock order | Codex's `_principal` (principal, then session, `FOR SHARE`) |
| Roles and capabilities | `staff_console.STAFF_ROLES`, `ASSIGNABLE` and `ELEVATED_ROLES`: the same source as SQLite #137 |
| Connections, timeouts and schema guard | `PostgresReservations` |

## Migration

The file is `005_staff_access.sql` on this branch, but the agreed number is **007**. Codex's 005 (#181) and 006
(#186) come first, and the file is renamed before review. The runner requires contiguous numbers, so it can't
be added as 007 until those two exist on main.

| Change | Purpose |
|---|---|
| `pilot_principal` role CHECK adds `staff`; shape CHECK adds "staff: no rider, no driver"; `UNIQUE (id, role)` | A staff account is a principal, and can't also be a rider or driver. |
| `staff_member` (status INVITED, ACTIVE, SUSPENDED or REMOVED; version) | Membership. A foreign key on `(principal_id, 'staff')` means only staff principals can join. |
| `staff_role_grant` | Role history with one open grant per member: a change ends the old row and adds a new one. Records `granted_by` and `approved_by`, with CHECKs that nobody grants or approves for themselves. Optional `expires_at`. |
| `staff_request` | Invitations, and elevated role changes waiting for a second admin. One open request per member. Lasts 72 hours. |
| `staff_audit` | Append-only, with a trigger that refuses UPDATE and DELETE. Holds the actor, action, target, before, after and reason. |
| `staff_command_receipt` | Idempotency keys for staff commands. It's separate from Codex's ride `command_receipt`, whose CHECKs stay untouched. |

It's forward-only and additive. Existing passenger and driver principals and sessions keep working, and a test
checks this through an upgrade.

## Rules (#137)

- **Who can manage:** only an ACTIVE member whose current, unexpired grant includes `staff.manage` (Admin, or
  the Lead) can invite, review, change roles or change status. Nobody can do any of these for themselves.
- **The Lead:** set up on the server only (`provision_test_member`). The console can't change the Lead's role or
  status.
- **Invitations:** go to an existing staff account that isn't on the team. The invited account accepts or
  declines once. An expired or declined invitation leaves the member REMOVED.
- **Routine roles** (Support, Safety, Operations, Membership) apply at once. **Elevated roles** (Admin,
  Treasurer, Auditor) wait for a second staff.manage member, who can't be the person who asked or the person the
  request is for.
- **Suspending or removing someone** disables the account, ends their sessions and rejects their open requests,
  all in the same transaction. Their next call is refused. They can be reinstated from SUSPENDED; REMOVED is final.
- **The last manager:** at least one ACTIVE staff.manage member always remains. Every change that could leave
  none locks all managers in one order before counting.
  - If two admins suspend each other at the same moment, exactly one suspension wins.
  - The other is refused with LAST_MANAGER, or its session is gone, or PostgreSQL breaks the deadlock and the
    call returns RETRY_SAME_KEY. A retry is then refused.
- **Idempotency and versions:** every command takes an idempotency key. Commands that change an existing row
  also take its `expected_version`, and a stale version is refused. A replay returns the first answer; a
  different payload under the same key is refused.
- **Audit:** exactly one audit row per command, with a reason of 3 to 280 characters.
- **Effect on capabilities:** a role change or expiry takes effect on the very next call, because capabilities
  are computed from the open grant every time.

## API (Python)

| Method | Who |
|---|---|
| `session(token)` and `capabilities(token)` | Any staff session. Returns the role, status and capabilities now. |
| `invite(token, key, account, role, reason)` | staff.manage |
| `review(token, key, request_id, expected_version, APPROVE or REJECT, reason)` | staff.manage, as a second person |
| `answer_invitation(token, key, request_id, accept)` | the invited account |
| `change_role(token, key, target, expected_version, role, reason)` | staff.manage |
| `set_status(token, key, target, expected_version, ACTIVE, SUSPENDED or REMOVED, reason)` | staff.manage |
| `roster(token, limit, after)` | staff.manage or audit.read. Lists members and open requests. |
| `audit_page(token, limit, before, target)` | audit.read |
| `my_invitations(token)` | the account itself |

`capabilities(token)` is the set the #188 console read models take in place of their trusted parameter. They'll
be connected once both are on main.

## Tests (`tests/test_postgres_staff_access.py`)

There is one boundary test, plus 12 that run against real PostgreSQL 16:
- capabilities equal the #137 roles;
- staff and ride principals stay apart, and Codex's ride and assignment commands refuse staff tokens;
- a routine invitation is accepted once and is idempotent;
- invitation rules: support refused, no self-invites, no LEAD, a reason is required, and an unknown account
  isn't found;
- an elevated invitation needs a second admin, and a stale version is refused;
- declined, rejected and expired invitations;
- role changes: an elevated change waits, only one request can be open, and history is kept;
- an expired grant has no capabilities;
- suspending, reinstating and removing someone, including sessions and sign-in;
- the last-manager race (repeated 5 times locally, stable);
- the roster and audit pages, and that the audit is immutable;
- an upgrade keeps existing principals and sessions.

```
RIDEGURU_TEST_PG_DSN=postgresql://rideguru_test@127.0.0.1:5432/rideguru_test RIDEGURU_REQUIRE_PG_TESTS=1 \
  python3 -m unittest tests.test_postgres_staff_access tests.test_postgres_reservations
```

The CI PostgreSQL job runs only `test_postgres_reservations.py`. A request to widen it is on #54.

## One change in a Codex file

`tests/test_postgres_reservations.py` asserted exactly 4 applied migrations in two places. Both now compare with
the number of files in `pg_migrations`, so any new migration, Codex's included, doesn't break them. Nothing else
in that file changed.

## Rollback

There's no down migration, which is the same policy as Codex's. Delete the test schema, then revert the branch.

## Not in this change

- HTTP and console wiring.
- A recovery path for when no second admin exists (#137's local recovery).
- Rate limiting at sign-in, beyond what Codex's login already does.
- Production staff accounts, SSO and Railway.
