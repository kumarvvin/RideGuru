# AI-enabled development governance — initial foundation

Mission: enable open participation without permitting unilateral changes to a
safety-critical mobility service. Contributors propose; AI agents advise;
independent qualified reviewers and enforced controls decide; release stewards
coordinate monitored deployment. Roles are delegated and auditable, not permanent
ownership of the community.

## Implemented now (no paid model/API)
- Standard-library deterministic changed-path classifier and evidence plan.
- Risk levels, relevant human review domains, baseline and specialty AI review roles,
  explicit no-merge/no-deploy authority, exact commit binding in git-diff mode.
- A GitHub pull-request checklist and a read-only advisory workflow which uses the
  base-commit classifier and compares immutable commit IDs. It does not run AI or
  change a branch, approval or deployment. Workflow edits must themselves be reviewed.
- Structured AI review contract, tests for high-risk and unknown paths, malformed
  input, critical governance modifications and absence of authorization.
- Run locally: `python -m governance.review_plan --paths backend/community_market.py README.md`
- In a Git repo: `python -m governance.review_plan --git-diff BASE_SHA HEAD_SHA`
  (replace both placeholders with full commits). Both old and new paths are classified
  if a file moves; a missing or inaccessible commit stops the command.

## Governance operating design

| Gate | Evidence | Accountability |
|---|---|---|
| Proposal | Issue, use case, acceptance tests, impact | Community proposes and triages |
| Design | Requirements, compatibility, safety/failure scenarios | Functional/domain reviewer |
| Implementation | Small scoped PR with tests | Contributor |
| AI advisory | Evidence-linked findings, missing evidence, model/version | Independent review runner |
| Technical verification | Trusted CI, regression, negative tests, security checks | Qualified maintainers |
| High-risk changes | Relevant specialist review and two independent approvals for critical changes | Delegated human reviewers |
| Release | Approved artifact, staged checks, rollback/recovery, change record | Separate release steward |
| Incident | Stop/rollback software, preserve ride/transaction state, recover confirmed commitments | Authorized on-call operations and safety responders |

AI cannot approve its own or anyone else's changes, set authoritative check status,
merge, deploy, access live records, or waive a human review. A path heuristic is
not verification of correctness: unknown paths are high-risk, but reviewers can
and must raise risk based on behavior, dependency changes, migrations or interactions.
A pull request may modify tests or workflow definitions, so an advisory job alone is
not an enforcement boundary. Do not trust contributor-supplied declarations as proof.

## Future enforcement
1. Set repository branch rules to require independently verified reviews and status
   checks, deny direct/force pushes, and protect policy/CI files. Assign verified
   reviewers only after community membership/role decisions; retain a transparent
   interim bootstrap process. Do not lock the solo maintainer out or pretend a
   synthetic identity is a reviewer.
2. Adopt protected CODEOWNERS and independent domain reviewer checks. Required code
   owner review alone does not ensure each domain reviewed; validate identity,
   distinct approvers, role, exact head commit and current policy in a trusted check.
3. Run model agents in a separate secret-free sandbox; use a vetted local model
   first where feasible. Evaluate models against a labeled corpus, track false
   positives/negatives, bind responses to the immutable base/head SHA, and record
   costs and failures. No provider or budget commitment by default.
4. Require reliable CI provenance, immutable dependencies/actions, security
   scanning, dependency/license checks, artifact attestations and manual review
   of destructive changes. Keep untrusted PR workflows read-only and secret-free;
   never run untrusted PR code in a privileged workflow.
5. Keep production release rights separate from repository write access. Deploy
   an immutable artifact through a protected environment, with staged rollout,
   canaries, error/booking/assignment/payment alarms and independent approval.
   A code rollback must not delete newer rides or transactions. Test backups,
   database compatibility, offline continuity and reserve dispatch.
6. Establish audit records, private vulnerability reporting and incident response
   with documented conflict controls, appeals, term-limited mandates and removal
   of compromised access. No launch until staffing, safety and legal gates pass.

This is the bootstrap increment in an existing owner-controlled, synthetic-only repository;
no independent maintainer approvals are represented. No branch protection has been configured by this increment. No actual model calls,
production release, external services, real passenger data or cloud spending.

The [governed contribution workflow](CONTRIBUTION_WORKFLOW.md) describes automatic proposal intake, exact-revision scope review, PR linkage and the optional local AI review adapter.
