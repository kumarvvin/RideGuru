# SPDX-License-Identifier: AGPL-3.0-only
"""Produce a deterministic risk-first review plan; never authorize a merge."""
import argparse
import json
import re
import subprocess
from pathlib import PurePosixPath

SCHEMA_VERSION = 1
LEVEL = {"low": 0, "medium": 1, "high": 2, "critical": 3}
SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")

# First matching rule wins. Unknown paths are high risk, not silently safe.
RULES = (
    ((".github/", "governance/", "tests/test_governance.py", "tests/test_proposal_governance.py", "GOVERNANCE.md",
      "CONTRIBUTING.md", "SECURITY.md", "LICENSE", "LICENSE-HISTORY.md",
      "docs/AI_DEVELOPMENT_GOVERNANCE.md", "docs/CONTRIBUTION_WORKFLOW.md", "docs/REQUIREMENTS.md",
      "docs/DEVELOPMENT_PLAN.md", ".gitignore", "LICENSES/"), "critical", ("governance", "security")),
    (("template.yaml", "scripts/setup_budget.py", "scripts/cloud_smoke.py",
      "requirements", "requirements-dev.txt", "requirements.txt", "pyproject.toml",
      "package.json", "package-lock.json", "poetry.lock", "infra/", "infrastructure/", "deploy/"), "critical", ("cloud", "security")),
    (("backend/community_market.py", "backend/app.py", "tests/test_community_market.py",
      "tests/test_app.py"), "critical",
     ("safety", "dispatch", "security", "finance")),
    (("backend/eligibility.py",
      "backend/schedule.py", "backend/return_optimizer.py",
      "tests/test_eligibility.py",
      "tests/test_foundation.py", "tests/test_return_optimizer.py",
      "community_local.py", "local.py", "backend/dispatch/", "backend/dispatch.py",
      "backend/booking/", "backend/booking.py", "backend/recovery/", "backend/recovery.py",
      "backend/safety/", "backend/safety.py", "backend/incidents/", "backend/incidents.py",
      "backend/cancellation.py", "backend/cancellation/"), "critical", ("safety", "dispatch", "security")),
    (("backend/pricing.py", "backend/service_packages.py", "tests/test_pricing.py",
      "tests/test_service_packages.py", "docs/PRICING_AND_ELIGIBILITY.md",
      "backend/payment.py", "backend/payments.py", "backend/payments/", "backend/finance/",
      "backend/ledger.py", "backend/ledger/"), "critical",
     ("finance", "safety")),
    (("backend/auth.py", "backend/auth/", "backend/identity.py", "backend/identity/",
      "backend/location.py", "backend/location/", "backend/privacy/", "migrations/"), "critical",
     ("security", "safety", "architecture")),
    (("backend/", "tests/", "scripts/", "web/"), "high",
     ("functional", "security")),
    (("docs/", "README.md"), "medium", ("functional",)),
)

AGENT_FOCUS = {
    "requirements": "Trace every behavioral change to requirements and edge-case acceptance criteria.",
    "architecture": "Check module boundaries, API compatibility, dependencies and failure modes.",
    "code": "Inspect correctness, concurrency, idempotency and maintainability.",
    "testing": "Identify test gaps, tests weakened or removed, regressions and negative cases.",
    "security": "Check least privilege, sensitive data, untrusted input, secrets and supply chain.",
    "safety": "Confirm eligibility, vehicle capacity, passenger protection and fail-safe handling.",
    "dispatch": "Check schedule conflicts, buffers, delays, release/re-offer and confirmed ride continuity.",
    "finance": "Check pricing, transparent fees, driver pay, payment idempotency and reconciliation.",
    "cloud": "Check deployment scope, reliability, cost, rollback and operational isolation.",
    "governance": "Check review independence, protected rules, contributor rights and auditability.",
    "functional": "Validate user workflows, accessibility, status feedback and expected behavior.",
}
BASE_AGENTS = ("requirements", "architecture", "code", "testing", "security")


def valid_path(path):
    if not isinstance(path, str) or not path or "\x00" in path or "\\" in path:
        raise ValueError("Invalid repository-relative path")
    if any(part in ("", ".", "..") for part in path.split("/")):
        raise ValueError("Invalid repository-relative path")
    if PurePosixPath(path).is_absolute() or any(ord(ch) < 32 for ch in path):
        raise ValueError("Invalid repository-relative path")
    return path


def match(path, pattern):
    return path.startswith(pattern) if pattern.endswith("/") else path == pattern


def classify_path(path):
    path = valid_path(path)
    for patterns, severity, roles in RULES:
        if any(match(path, p) for p in patterns):
            return severity, roles
    return "high", ("functional", "security", "architecture")


def make_plan(paths, base_sha=None, head_sha=None):
    for sha in (base_sha, head_sha):
        if sha is not None and not SHA_RE.fullmatch(sha):
            raise ValueError("Commit SHAs must be full 40-character hexadecimal hashes")
    paths = sorted(set(valid_path(p) for p in paths))
    risk = "low"
    roles = set()
    changes = []
    for path in paths:
        severity, domains = classify_path(path)
        if LEVEL[severity] > LEVEL[risk]:
            risk = severity
        roles.update(domains)
        changes.append({"path": path, "risk": severity, "domains": list(domains)})
    agents = sorted(set(BASE_AGENTS) | roles) if paths else []
    evidence = ["requirements and acceptance criteria", "diff and exact commit identifiers",
                "test results from trusted CI", "review of removed/weakened tests",
                "known risks and rollback or recovery impact"] if paths else []
    if risk in ("high", "critical"):
        evidence.extend(["negative and failure-path tests", "independent relevant-domain review"])
    if risk == "critical":
        evidence.extend(["second independent qualified review", "security/safety impact assessment",
                         "explicit release and recovery plan before production"])
    return {
        "schema_version": SCHEMA_VERSION,
        "base_sha": base_sha, "head_sha": head_sha,
        "risk": risk,
        "changes": changes,
        "review_agents": [{"agent": a, "focus": AGENT_FOCUS[a]} for a in agents],
        "required_human_review_domains": sorted(roles),
        "minimum_independent_human_approvals": 0 if not paths else (2 if risk == "critical" else 1),
        "required_evidence": evidence,
        "merge_authorized": False,
        "production_deploy_authorized": False,
        "mode": "advisory_plan_only",
        "ai_model_called": False,
        "warning": ("Risk is path-based and conservative, not a security verdict. "
                    "Human reviewers must raise risk for behavior or context. "
                    "Do not use this report as proof of approval."),
    }


def changed_paths(base, head):
    for sha in (base, head):
        if not SHA_RE.fullmatch(sha):
            raise ValueError("Use full 40-character commit SHAs")
    # Tree comparison detects old and new paths for renames (no rename folding).
    result = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", base, head, "--"],
        check=True, stdout=subprocess.PIPE)
    return [part.decode("utf-8", errors="strict") for part in result.stdout.split(b"\x00") if part]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    choice = p.add_mutually_exclusive_group(required=True)
    choice.add_argument("--paths", nargs="+", help="Repository-relative changed paths")
    choice.add_argument("--git-diff", nargs=2, metavar=("BASE_SHA", "HEAD_SHA"))
    args = p.parse_args()
    try:
        if args.git_diff:
            base, head = args.git_diff
            report = make_plan(changed_paths(base, head), base, head)
        else:
            report = make_plan(args.paths)
        print(json.dumps(report, indent=2, ensure_ascii=True))
    except (ValueError, UnicodeDecodeError, subprocess.CalledProcessError) as exc:
        p.exit(2, f"Could not classify change set: {exc}\n")


if __name__ == "__main__":
    main()
