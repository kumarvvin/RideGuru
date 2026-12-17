# SPDX-License-Identifier: AGPL-3.0-only
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from governance.review_plan import changed_paths, classify_path, make_plan

class GovernancePlanTests(unittest.TestCase):
    def test_safety_critical(self):
        plan = make_plan(["backend/community_market.py"])
        self.assertEqual(plan["risk"], "critical")
        self.assertEqual(plan["minimum_independent_human_approvals"], 2)
        self.assertIn("safety", plan["required_human_review_domains"])
        self.assertIn("dispatch", [x["agent"] for x in plan["review_agents"]])

    def test_workflow_and_governance_are_critical(self):
        for path in (".github/workflows/ci.yml", "governance/review_plan.py",
                     "tests/test_governance.py", "LICENSE", "GOVERNANCE.md", "requirements-dev.txt", ".gitignore"):
            with self.subTest(path=path):
                self.assertEqual(classify_path(path)[0], "critical")

    def test_payment_or_pricing_requires_financial_review(self):
        plan = make_plan(["backend/pricing.py"])
        self.assertIn("finance", plan["required_human_review_domains"])
        self.assertEqual(plan["risk"], "critical")

    def test_mixed_changes_elevate_risk(self):
        plan = make_plan(["README.md", "web/community.html", "backend/pricing.py"])
        self.assertEqual(plan["risk"], "critical")
        self.assertIn("functional", plan["required_human_review_domains"])

    def test_unknown_file_is_not_low_risk(self):
        for path in ("new-module.py", "a/b/new-workflow", "unexpected.lock"):
            self.assertEqual(classify_path(path)[0], "high")

    def test_tests_are_reviewed(self):
        self.assertEqual(classify_path("tests/test_eligibility.py")[0], "critical")
        self.assertEqual(classify_path("tests/test_something_new.py")[0], "high")

    def test_never_grants_authority(self):
        for paths in ([], ["README.md"], ["backend/app.py"], ["unknown.py"]):
            with self.subTest(paths=paths):
                plan = make_plan(paths)
                self.assertFalse(plan["merge_authorized"])
                self.assertFalse(plan["production_deploy_authorized"])
                self.assertFalse(plan["ai_model_called"])

    def test_invalid_paths_fail_closed(self):
        for path in ("", "../secrets", "/etc/passwd", "backend//file",
                     "a/./b", "a\nb", "a\\b", "x\x00y"):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    make_plan([path])

    def test_exact_commit_binding(self):
        p = make_plan(["README.md"], "a"*40, "b"*40)
        self.assertEqual(p["head_sha"], "b"*40)
        with self.assertRaises(ValueError):
            make_plan(["README.md"], "main", "b"*40)

    def test_critical_future_modules(self):
        for path in ("backend/payments.py", "backend/dispatch/reassign.py",
                     "backend/location.py", "migrations/001.sql", "docs/REQUIREMENTS.md"):
            with self.subTest(path=path):
                self.assertEqual(classify_path(path)[0], "critical")

    def test_git_diff_detects_both_moved_paths(self):
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as temp:
            def git(*args):
                return subprocess.check_output(["git", *args], cwd=temp, stderr=subprocess.DEVNULL).decode().strip()
            git("init")
            git("config", "user.email", "test@example.invalid")
            git("config", "user.name", "Synthetic test")
            git("config", "commit.gpgsign", "false")
            root = Path(temp)
            (root / "backend").mkdir()
            (root / "backend/pricing.py").write_text("price = 1\n")
            git("add", ".")
            git("commit", "-m", "base")
            base = git("rev-parse", "HEAD")
            git("mv", "backend/pricing.py", "README.md")
            git("commit", "-m", "move")
            head = git("rev-parse", "HEAD")
            try:
                os.chdir(temp)
                paths = changed_paths(base, head)
            finally:
                os.chdir(cwd)
            self.assertEqual(set(paths), {"backend/pricing.py", "README.md"})
            self.assertEqual(make_plan(paths, base, head)["risk"], "critical")

    def test_deterministic_order_and_deduplication(self):
        self.assertEqual(make_plan(["web/index.html", "README.md", "README.md"]),
                         make_plan(["README.md", "web/index.html"]))

if __name__ == "__main__":
    unittest.main()
