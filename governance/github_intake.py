# SPDX-License-Identifier: AGPL-3.0-only
"""Trusted GitHub issue triage and read-only linked PR scope verification."""
import argparse
import json
import os
import re
import sys
import urllib.request
from pathlib import Path
from .proposal import is_feature, proposal_plan, positive_id, review_comment, scope_state

REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
MARKER = "<!-- rideguru-proposal-governance:v1 -->"
PR_ISSUE = re.compile(r"^Proposal: #([1-9][0-9]*)$", re.M)
PR_REV = re.compile(r"^Proposal revision: ([0-9a-f]{64})$", re.M)

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

class GitHub:
    def __init__(self, repo, token):
        if not REPO.fullmatch(repo) or any(x in (".", "..") for x in repo.split("/")):
            raise ValueError("Invalid GitHub repository")
        if not token:
            raise ValueError("Missing GitHub token")
        self.repo, self.token = repo, token
        self.base = "https://api.github.com/repos/" + repo
        self.open = urllib.request.build_opener(NoRedirect(), urllib.request.ProxyHandler({}))

    def request(self, suffix="", method="GET", body=None):
        raw = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + suffix, data=raw, method=method,
             headers={"Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json",
                      "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json",
                      "User-Agent": "RideGuru-Governance"})
        with self.open.open(req, timeout=20) as res:
            data = res.read(4_000_001)
        if len(data) > 4_000_000:
            raise ValueError("GitHub response too large")
        return json.loads(data)

    def comments(self, number):
        result = []
        for page in range(1, 11):
            items = self.request(f"/issues/{number}/comments?per_page=100&page={page}")
            if not isinstance(items, list):
                raise ValueError("Invalid comment response")
            result.extend(items)
            if len(items) < 100:
                return result
        raise ValueError("More than 1000 comments; independent manual review required")

def load_roster(roster=None):
    if roster is None:
        roster = json.loads(Path(__file__).with_name("scope_reviewers.json").read_text(encoding="utf-8"))
    keys = {"version", "allow_repository_owner", "reviewer_ids"}
    if not isinstance(roster, dict) or not (
            (roster.get("version") == 1 and set(roster) == keys) or
            (roster.get("version") == 2 and set(roster) == keys | {"solo_maintainer"})):
        raise ValueError("Invalid trusted reviewer roster")
    if type(roster["allow_repository_owner"]) is not bool or not isinstance(roster["reviewer_ids"], list):
        raise ValueError("Invalid trusted reviewer roster")
    if not all(positive_id(i) for i in roster["reviewer_ids"]):
        raise ValueError("Invalid reviewer identity in trusted roster")
    solo = roster.get("solo_maintainer")
    if solo is not None:
        if not isinstance(solo, dict) or set(solo) != {"enabled", "decided_by", "decided_on", "reason"} \
                or type(solo["enabled"]) is not bool or not isinstance(solo["reason"], str) or len(solo["reason"]) < 40:
            raise ValueError("Solo-maintainer override needs enabled, decided_by, decided_on and a written reason")
    return roster

def bootstrap_reviewers(metadata, roster=None):
    roster = load_roster(roster)
    ids = set(roster["reviewer_ids"])
    owner = metadata.get("owner") or {}
    if roster["allow_repository_owner"] and owner.get("type") == "User":
        if not positive_id(owner.get("id")):
            raise ValueError("Invalid repository owner identity")
        ids.add(owner["id"])
    return ids

def self_approval_ids(metadata, roster=None):
    """The owner may approve work authored under their own account only when the
    roster records an explicit, reasoned solo-maintainer decision (#36)."""
    roster = load_roster(roster)
    solo = roster.get("solo_maintainer") or {}
    owner = metadata.get("owner") or {}
    if solo.get("enabled") and roster["allow_repository_owner"] and owner.get("type") == "User" \
            and positive_id(owner.get("id")):
        return {owner["id"]}
    return set()

def load_proposal(api, number):
    if not positive_id(number):
        raise ValueError("Invalid issue number")
    issue = api.request(f"/issues/{number}")
    if issue.get("pull_request") or not is_feature(issue.get("title")) or issue.get("number") != number:
        raise ValueError("Referenced issue is not a feature proposal")
    plan = proposal_plan(api.repo, issue)
    comments = api.comments(number)
    metadata = api.request()
    return plan, comments, bootstrap_reviewers(metadata), self_approval_ids(metadata)

def publish_intake(api, number):
    plan, comments, ids, solo = load_proposal(api, number)
    state = scope_state(plan, comments, ids, self_approvers=solo)
    body = review_comment(plan, state)
    # No untrusted issue text is copied to a bot comment. Update only our own marker.
    existing = [c for c in comments if (c.get("user") or {}).get("login") == "github-actions[bot]"
                and (c.get("user") or {}).get("type") == "Bot"
                and (c.get("body") or "").startswith(MARKER) and positive_id(c.get("id"))]
    if existing:
        if existing[0].get("body") != body:
            api.request(f"/issues/comments/{existing[0]['id']}", "PATCH", {"body": body})
    else:
        api.request(f"/issues/{number}/comments", "POST", {"body": body})
    return {"issue": number, "risk": plan["risk"], "state": state, "revision": plan["revision"]}

def verify_pr(api, pr):
    body = pr.get("body") or ""
    issues, revisions = PR_ISSUE.findall(body), PR_REV.findall(body)
    author = (pr.get("user") or {}).get("id")
    if len(issues) != 1 or len(revisions) != 1 or not positive_id(author):
        raise ValueError("PR needs exactly one Proposal: #NUMBER and Proposal revision: SHA256")
    plan, comments, ids, solo = load_proposal(api, int(issues[0]))
    if revisions[0] != plan["revision"]:
        raise ValueError("Proposal revision is stale; update PR and obtain a new decision")
    state = scope_state(plan, comments, ids, additional_excluded=(author,), self_approvers=solo)
    if state != "scope_approved":
        raise ValueError(f"Independent proposal scope decision missing: {state}")
    return {"issue": plan["issue_number"], "revision": plan["revision"], "scope": state,
            "risk_floor": plan["risk"], "minimum_pr_approvals": plan["minimum_pr_approvals"],
            "merge_authorized": False, "production_deploy_authorized": False}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("intake", "check-pr"))
    args = parser.parse_args()
    try:
        api = GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
        with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as file:
            event = json.load(file)
        if event.get("repository", {}).get("full_name", "").lower() != api.repo.lower():
            raise ValueError("Event and configured repository differ")
        if args.mode == "intake":
            result = publish_intake(api, event["issue"]["number"])
        else:
            # Fetch current PR from trusted API; don't trust editable body in a stale event.
            number = event["pull_request"]["number"]
            if not positive_id(number):
                raise ValueError("Invalid PR number")
            pr = api.request(f"/pulls/{number}")
            if pr.get("head", {}).get("sha") != event["pull_request"]["head"]["sha"]:
                raise ValueError("PR head changed; rerun review")
            result = verify_pr(api, pr)
        print(json.dumps(result, indent=2, ensure_ascii=True))
    except Exception as exc:
        # Error classes and fixed validation errors only; never print raw HTTP bodies/tokens.
        message = str(exc) if type(exc) is ValueError else type(exc).__name__
        message = re.sub(r"[\r\n\x00-\x1f]", " ", message)[:300]
        print("Governance check unavailable or blocked: " + message, file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
