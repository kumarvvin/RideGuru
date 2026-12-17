# SPDX-License-Identifier: AGPL-3.0-only
"""The active product is RideGuru; historical Git commits are out of scope."""
import unittest
from pathlib import Path


class ProductBranding(unittest.TestCase):
    def test_active_text_uses_one_product_name(self):
        root = Path(__file__).resolve().parents[1]
        retired = "Aero" + "Ride"
        suffixes = {".md", ".html", ".py", ".yaml", ".yml", ".json", ".cjs", ".txt"}
        violations = []
        for path in root.rglob("*"):
            rel = path.relative_to(root)
            if any(x.startswith(".") and x != ".github" or x == "__pycache__" for x in rel.parts):
                continue
            if path.is_file() and path.suffix in suffixes:
                if retired.casefold() in path.read_text(encoding="utf-8").casefold():
                    violations.append(str(rel))
        self.assertEqual(violations, [])
        self.assertIn("<h1>RideGuru</h1>", (root / "web/community.html").read_text(encoding="utf-8"))
        self.assertIn("<h1>RideGuru</h1>", (root / "web/index.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
