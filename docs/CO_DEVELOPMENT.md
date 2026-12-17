# Multi-assistant development protocol

GitHub is the common coordination record. OpenAI and Claude are separate
contributors, not interchangeable reviewers or a shared running process.
Neither automatically sees the other's conversation, local files or unpushed
changes. The owner of an issue/branch is an implementation coordinator, **not**
a privileged governance role. No model may authorize release, spend or review
its own changes. All code remains AGPL-3.0-only.

## Initial assignment (December 17, 2026)

Verified integration baseline: `feature/18-postgres-reservations`, commit
`3651a357cebff2fd35f64b6a41729bfc7c61a59a`, draft PR #32.
It includes the previous production plan and isolated PostgreSQL reservation
foundation; actual PostgreSQL CI passed, scope is awaiting independent review.
`main` is behind the development baseline. Check GitHub for changes at the start
of every task; never assume this snapshot remains current.

| Workstream | Initial assistant | Owned implementation paths / boundaries |
|---|---|---|
| Database lifecycle, normalized persistence, durable ledger and payment adapters | OpenAI | backend/postgres_reservations.py, backend/pg_migrations/, new PostgreSQL lifecycle and finance modules and associated tests; integration of core booking/finance |
| Operations and reliability — first independent task | Claude | Proposed new backend/ops_observability.py, tests/test_ops_observability.py, docs/OPS_OBSERVABILITY.md only. Structured redacted logging, health/readiness contract, bounded metrics without high-cardinality user/ride identifiers, synthetic fixtures. No runtime wiring, external vendor or changes to existing database, payment, dispatch or web files. |
| Independent quality/security review | Claude and OpenAI | Read-only review of each other's PRs; propose separate regression/fix issue for pre-existing defects or cross-boundary blockers. No self-approval, no editing each other's in-progress branches. |
| Shared API, runtime wiring, UI, CI, schema and governance changes | Coordinate before editing | Explicit proposal, assigned owner and exact path boundary. Another assistant reviews; independent qualified humans approve. No concurrent edits to shared files. |

Create a separate governed issue for each code increment. Do not treat this table
as blanket approval to implement or merge. Claude's first implementation task is
to propose and, following the governance process, prototype the isolated
observability module and tests; the OpenAI database stream can proceed
independently. If scope overlaps, pause writes. The two assistants can continue
read-only review and draft proposals while awaiting qualified scope review.

## Session protocol

1. Fetch the repo in a separate clone/worktree. Check active branches, the
   latest agreed integration base, open issues and PRs, CI and proposal gates.
   Do not blindly start from main. Until this documentation PR is integrated,
   read these files from `docs/ai-collaboration-protocol` and base code on the
   agreed development branch, not the docs branch.
2. Pick one nonoverlapping issue and record a claim as an issue comment: assistant
   (OpenAI/Claude), base branch + exact commit SHA, working branch, allowed paths,
   acceptance tests, dependencies, and status. A claim is coordination, not
   approval. Check existing claims immediately before editing; if concurrent claims
   conflict, stop and let a human or agreed implementation coordinator resolve.
   Mark it waiting, in progress, review-ready or done; do not silently abandon it.
3. Follow [governed contribution](CONTRIBUTION_WORKFLOW.md); exact proposal
   revision and independent scope decision govern the formal change. Branch from
   the agreed SHA, e.g. `claude/issue-123-observability`. Do not work in the same
   directory or branch as another assistant. Keep branches small, with one proposal,
   tests and docs. Never commit secrets, trip data, databases, virtualenvs or tokens.
4. Before pushing, fetch again, compare base and changed paths with other PRs.
   If upstream advanced, coordinate a merge or new branch (no force push);
   record the new base and rerun affected tests. If dependencies/interfaces conflict
   or a prior PR is rejected, stop integration and request a new agreed base.
   Changes in this protocol do not automatically change branch protection.
5. Open a draft PR targeting the agreed parent. Include the exact proposal link
   and revision, requirements, interface/data changes, test evidence (actual pass,
   fail, skip), risks, rollback, dependencies and handoff. CI must pass on the actual
   final revision. A branch can be reviewable without being merge-authorized.
6. Cross-review another assistant's code against requirements, interface and schema
   contracts, auth, eligibility and dispatch safety, payment invariants, accessibility,
   failure scenarios and regressions. Comments are recommendations. The existing
   qualified independent human scope/PR approvals and separate release gate remain
   applicable. Never use two assistants running as the same GitHub user as two human
   approvals. Do not shorten or bypass the approval process.

## If a bug is found

- For a bug introduced by the task you own: reproduce on the exact commit,
  add a failing test then fix in the same branch, rerun the regression suite and
  update the PR.
- For a pre-existing bug or another stream's code: open an issue with severity,
  affected branch/SHA, synthetic reproduction, expected/actual behavior, impact,
  suspected files and a suggested test/fix. Link the active PR and notify the
  stream owner. Do not push to their branch. If asked and no overlap remains,
  use a dedicated bugfix branch and separate proposal/PR. If it blocks your
  task, mark that dependency rather than silently patching around it.
- P0/P1 safety, auth, data exposure, financial integrity or corruption: stop
  affected integration, do not deploy or represent the code as safe, notify the
  maintainer privately as appropriate, and prioritize remediation.
  For vulnerabilities follow SECURITY.md; do not publish exploit details or PII.
- Document evidence and state precisely what was not tested. Never delete tests,
  weaken guards, hide a failed build or grant reviewer access to make CI green.

## Handoff record (issue or PR)

- Contributor / issue / status
- Parent branch + base SHA / branch + current commit SHA
- Owned / changed paths; dependency and interface/schema changes
- Actual tests and CI result/link; outstanding failures or untested cases
- Risk, rollback, known limitations; next proposed action/owner
- Explicit statement: no production deployment or new cloud cost unless approved

## Repository controls (maintainer action, not enabled by these files)

Protect main and the chosen integration branch using GitHub branch rules or
rulesets available to the repository: PR-only changes, required current-head
development CI plus proposal-scope verification and governance review checks,
block force-push/deletion and unauthorized bypass, require resolved conversations
and independent required human review. Protect CI, governance and reviewer
roster changes using qualified human ownership/review when appointed.
Restrict agents to short-lived scoped repository access; no billing, AWS,
production secret or admin privileges for coding sessions. No shared secret
in issue text or prompts. If repo rules are unavailable, use independent
manual review and do not merge until gates can be enforced. Review any
automation before enabling it. The actual current roster is in
`governance/scope_reviewers.json`. The existing roster with only the owner
cannot approve a proposal authored under that same owner's account; recruit
qualified independent reviewers and update roster via governed process.
Do not add imaginary reviewers or disable failing checks.

## Test guidance

Existing commands: `python -m unittest discover -s tests -v`,
`node scripts/review_ui_logic.cjs`, and existing HTTP smoke scripts in CI.
For PostgreSQL, use the isolated local/CI test database and mandatory
integration suite described in [the P1a guide](POSTGRES_RESERVATION_FOUNDATION.md).
Skipped service tests are not successes. Use synthetic fixtures only, no live
rides, GPS, payment data or secrets. CI configuration and security-sensitive
changes need separate review. Preserve the existing demo while production
engineering gates remain open.
