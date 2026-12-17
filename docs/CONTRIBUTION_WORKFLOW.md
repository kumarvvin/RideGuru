# Governed contribution: from feature idea to release

## Start here

Open a [feature proposal](https://github.com/kumarvvin/RideGuru/issues/new?template=feature.yml).
Use the form even for substantial bug fixes; keep vulnerability details out of public issues.
The proposal describes the problem, intended behavior, affected domains, acceptance tests,
failure scenarios, data/privacy implications and costs. There is no promise of payment or
authorization to spend. Public code and proposals are available to everyone.

## Automatic lifecycle

1. **Submit** — the GitHub issue form prefixes the title with `[Feature]`.
2. **Triage** — a default-branch GitHub Action reads the issue as data (never as executable
   input). It creates or updates a bot comment with completeness, conservative risk,
   specialty AI reviewers, expected evidence, and a SHA-256 proposal revision. It does
   not call a model. Public comments are untrusted except identity and metadata returned
   by GitHub; no proposal text is interpolated into shell commands.
3. **Review scope** — a qualified reviewer checks business fit, risks and acceptance criteria.
   The initial roster allows the personal repository owner, but not self-approval.
   A reviewer comments exactly as follows, using the current full revision:

       /governance approve-scope <64-character revision>
       Reason: Explain why this scope and acceptance criteria are appropriate.

   To request changes, replace `approve-scope` with `request-changes`.
   Only GitHub user IDs from the current trusted roster are recognized; they must be distinct
   from the proposal author, and the PR linking that issue must also have an independent
   scope reviewer. Editing title/body changes the revision, making older decisions stale.
   The bot updates on feature edits, reopen/close and decision comments. A reviewer can
   change their current decision with a new exact-revision command. The command record and
   update history remain on the issue. Verify status against the issue, not a screenshot.
4. **Develop** — fork/branch, write tests, open a PR. Put exactly one line
   `Proposal: #NUMBER` and a second line `Proposal revision: SHA256` in the PR body
   (actual number and full hash).
5. **Verify** — the read-only proposal-link workflow reads the current issue, independent
   approval, revision and PR metadata using base-branch code. A stale, missing, closed or
   unapproved proposal returns a failed check. Independent PR review uses the actual
   changed-path classifier; risk is never reduced below the proposal risk floor. Scope
   approval merely authorizes work on the proposed design, not a merge. Review changes
   against actual requirements, code and tests; if scope changes, revise the issue.
6. **Merge/release** — trusted reviewers independently evaluate evidence, risk, security
   and regression results. Critical proposals need two qualified independent PR reviewers,
   as do critical code changes. The checks here do not enforce that count. A release steward
   separately approves an immutable build for staged deployment and recovery.

## Authority roster

`governance/scope_reviewers.json` is the initial trusted roster configuration.
It holds numerical GitHub account IDs, not names supplied by contributors. Initially it
allows the personal repository owner and has no additional reviewer IDs. Community
maintainers can be appointed through a recorded and independently reviewed process;
update the roster only after identity, qualifications, term, conflicts and role are
verified. A repository transfer to an organization requires an explicit roster. Remove
revoked reviewers promptly. Protect the roster, workflows and policy files via branch
rules before inviting untrusted collaborators. Do not add fictitious identities or use AI
as an approver. A proposal authored by the only eligible human reviewer stays pending
until there is another authorized reviewer. Bump the proposal policy version when scope
approval semantics change.

## AI review: opt-in local model, no external API

An optional local review runner invokes an installed Ollama model through the fixed
loopback endpoint (127.0.0.1:11434). It does not use GitHub credentials, call cloud
models, write comments, or run on untrusted pull requests. Ollama must be configured
in local-only mode (set `OLLAMA_NO_CLOUD=1` on the server and restart); do not expose
Ollama or a self-hosted runner to public workflows. Model selection, hardware, model
license and quality require review. No model is installed or selected automatically.

Fetch the public GitHub issue JSON manually (or export it through a trusted read-only
client). Review/redact it before model use; never submit real trip, identity, payment,
or private vulnerability information. Run from the repository root:

    python -m governance.proposal_ai --repository kumarvvin/RideGuru --issue-json issue.json --model INSTALLED_LOCAL_MODEL --agents requirements dispatch safety --confirm-public-local-only

Choose agents from the bot's plan and a locally installed model. The runner sends only
public proposal content and policy guidance, validates JSON output and binds each finding
to the proposal revision and specialist role. Malformed/unavailable inference becomes
NEEDS_EVIDENCE and never authorizes a decision. The output stays local for a human
reviewer to evaluate; do not publish unreviewed model-generated text. The runner is
not an always-on model service; a dedicated sandboxed pull-only worker or a separately
approved budgeted hosted provider is a subsequent phase. No cloud model calls or paid
subscriptions are enabled.

## Limits and enforcing the workflow
- The automated intake and scope check are functional, but branch protection has not
  yet been enabled. They are advisory/checking mechanisms, not unbypassable merge gates.
- A feature edit or withdrawn approval can happen after a PR check passed. Issue edits
  do not automatically trigger a new PR workflow run. Re-run or edit the PR and
  independently re-fetch scope immediately before merge. Future trusted merge-time
  enforcement must re-verify exact issue revision, active roster, approvals, and PR head.
- The workflow file itself may be changed in a PR. Use protected repo rules and trusted
  check provenance, independently review all policy/CI changes, and never treat a
  contributor-controlled status or an AI answer as authorization.
- The scope check accepts one independent scope approval, even for critical features.
  The separate critical-change two-person specialist PR/release review remains mandatory
  policy, not implemented technical enforcement.
- The issue event job has only issues:write and contents:read, executes default branch
  code, and never checks out PR code. The PR scope workflow is read-only. The repository
  currently contains no production credentials or infrastructure.
- Issue form quality checks are structural, not proof the feature is useful or safe.
  Report statuses are not awards, contractual commitments or funding approvals.
- GitHub public standard Actions runners are used; no AWS resources are configured.
