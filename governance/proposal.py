# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic feature intake and scope decisions; never merge or deploy."""
import hashlib
import json
import re
from .review_plan import BASE_AGENTS, AGENT_FOCUS

POLICY_VERSION = "proposal-v1"
FIELDS = ("Problem and beneficiaries", "Proposed behavior", "Affected domains",
          "Acceptance criteria", "Failure and safety scenarios", "Data and privacy",
          "Costs and dependencies")
DOMAIN_ROLES = {
    "Passenger experience": ("functional",),
    "Driver experience": ("functional", "safety"),
    "Dispatch and scheduling": ("dispatch", "safety"),
    "Safety and eligibility": ("safety", "security"),
    "Pricing and payments": ("finance", "safety"),
    "Privacy and security": ("security", "safety"),
    "Infrastructure and reliability": ("cloud", "security"),
    "Governance and finance": ("governance", "finance"),
    "Documentation only": ("functional",),
    "Other or uncertain": ("functional", "architecture", "security"),
}
# Conservative text signal adding domains, never lowering declared risk.
SIGNALS = {
    "dispatch": r"\b(?:dispatch|flight|delay|reassign|pickup|no.show|cancel|booking|ride release)\w*\b",
    "safety": r"\b(?:safety|eligib|background|incident|sos|emergency|child|seat|capacity)\w*\b",
    "finance": r"\b(?:pricing|fare|payment|payout|refund|commission|reward|billing|fee)\w*\b",
    "security": r"\b(?:privacy|location|tracking|identity|credential|permission|auth|personal data|security)\w*\b",
    "cloud": r"\b(?:deployment|outage|database|infrastructure|aws|cloud|availability)\w*\b",
    "governance": r"\b(?:governance|voting|approval|reviewer|maintainer|license)\w*\b",
}
CRITICAL_ROLES = {"dispatch", "safety", "finance", "security", "cloud", "governance"}
DECISION = re.compile(r"\A/governance (approve-scope|request-changes) ([0-9a-f]{64})\nReason: ([^\n]{15,500})\Z")
MAX_BODY = 24_000


def is_feature(title):
    return isinstance(title, str) and title.startswith("[Feature]")


def positive_id(value):
    return type(value) is int and value > 0


def parse_form(body):
    if not isinstance(body, str) or len(body) > MAX_BODY:
        return {}, list(FIELDS)
    values = {}
    duplicates = set()
    heading = None
    chunks = []
    def save():
        if heading in FIELDS:
            if heading in values:
                duplicates.add(heading)
            values[heading] = "\n".join(chunks).strip()
    for line in body.splitlines():
        if line.startswith("### "):
            save()
            heading = line[4:].strip()
            chunks = []
        else:
            chunks.append(line)
    save()
    missing = [f for f in FIELDS if f in duplicates or
               len(values.get(f, "").strip()) < 3 or values.get(f) == "_No response_"]
    return values, missing


def proposal_plan(repository, issue):
    number = issue.get("number")
    title, body = issue.get("title"), issue.get("body")
    author = (issue.get("user") or {}).get("id")
    if not positive_id(number) or not positive_id(author) or not is_feature(title):
        raise ValueError("Not a valid feature issue")
    body = body if isinstance(body, str) else ""
    revision = hashlib.sha256(json.dumps([POLICY_VERSION, repository, number, title, body],
                                         ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    values, missing = parse_form(body)
    selection = [x.strip().removeprefix("- ").strip() for x in re.split(r"[,\n]", values.get("Affected domains", "")) if x.strip()]
    if not selection or any(x not in DOMAIN_ROLES for x in selection):
        if "Affected domains" not in missing:
            missing.append("Affected domains")
    roles = set()
    for domain in selection:
        roles.update(DOMAIN_ROLES.get(domain, ("architecture", "security")))
    # Include substantive prose but not headings, which mention all risk domains.
    text = " ".join([title] + [v for k, v in values.items() if k != "Affected domains"])
    for role, pattern in SIGNALS.items():
        if re.search(pattern, text, re.IGNORECASE):
            roles.add(role)
    if roles & CRITICAL_ROLES or missing:
        risk = "critical"
    elif selection == ["Documentation only"]:
        risk = "medium"
    else:
        risk = "high"
    evidence = ["Complete proposal fields", "Independent scope decision on this revision",
                "Acceptance and negative tests", "Linked PR with revision hash",
                "Actual changed-path risk review and verified CI"]
    if risk == "critical":
        evidence.extend(["Specialist review of affected domains", "Two independent qualified PR approvals",
                         "Safe rollback and continuity plan before release"])
    return {
        "policy_version": POLICY_VERSION, "repository": repository, "issue_number": number,
        "revision": revision, "author_id": author, "missing": missing, "risk": risk,
        "domains": sorted(roles), "review_agents": [
            {"agent": a, "focus": AGENT_FOCUS[a]} for a in sorted(set(BASE_AGENTS) | roles)],
        "evidence": evidence, "minimum_pr_approvals": 2 if risk == "critical" else 1,
        "merge_authorized": False, "production_deploy_authorized": False,
        "ai_model_called": False,
        "state": "closed" if issue.get("state") != "open" else (
            "needs_information" if missing else "awaiting_scope_review"),
    }


def scope_state(plan, comments, reviewer_ids, additional_excluded=(), self_approvers=()):
    """Trust only platform-provided user IDs and exact current revision decisions.

    Scope is permission to proceed within the plan, NOT permission to merge/deploy.
    Caller must obtain comments and authorized reviewer IDs from trusted sources.
    `self_approvers` are reviewers allowed to decide on work authored under their
    own account; only a recorded solo-maintainer decision supplies them (#36).
    """
    if plan["state"] != "awaiting_scope_review":
        return plan["state"]
    excluded = {plan["author_id"], *additional_excluded} - set(self_approvers)
    decisions = {}
    # Use numeric GitHub IDs in chronological order; edits use updated_at.
    def order(c):
        return str(c.get("updated_at") or c.get("created_at") or ""), c.get("id", 0)
    for c in sorted(comments, key=order):
        user = c.get("user") or {}
        who = user.get("id")
        if not positive_id(who) or who not in reviewer_ids or who in excluded or user.get("type") != "User":
            continue
        match = DECISION.fullmatch(c.get("body") or "")
        if match and match[2] == plan["revision"]:
            decisions[who] = match[1]
    if "request-changes" in decisions.values():
        return "changes_requested"
    if "approve-scope" in decisions.values():
        return "scope_approved"
    return "awaiting_scope_review"


def review_comment(plan, state):
    """Render only fixed strings and trusted/computed fields, not issue prose."""
    lines = ["<!-- rideguru-proposal-governance:v1 -->", "## Governance intake — advisory",
             "", f"**State:** `{state}`  ", f"**Risk:** `{plan['risk']}`  ",
             f"**Proposal revision:** `{plan['revision']}`  ",
             f"**Policy:** `{plan['policy_version']}`", "",
             "### Review domains", ", ".join(plan["domains"]) or "Unknown; reviewer triage required.",
             "", "### Proposed AI review agents",
             *[f"- {a['agent']}: {a['focus']}" for a in plan["review_agents"]],
             "", "### Required evidence", *[f"- {x}" for x in plan["evidence"]]]
    if plan["missing"]:
        lines += ["", "### Missing or invalid fields", *[f"- {x}" for x in plan["missing"]]]
    lines += ["", "### Independent scope decision",
              "An authorized reviewer who is not the proposal author can comment:",
              "```text", f"/governance approve-scope {plan['revision']}",
              "Reason: Describe the verified scope and acceptance criteria.", "```",
              "Use `request-changes` instead to request revisions. An edit changes the hash.",
              "", "This automated report contains deterministic triage, not a live AI review. "
              "Scope approval does not authorize merging, deploying, compensation, spending, or live rides. "
              "At initial bootstrap the repository owner is the only rostered scope reviewer; "
              "maintainers can appoint independently verified reviewers through the trusted roster. "
              "The proposal and PR authors cannot approve their own scope." ]
    return "\n".join(lines)
