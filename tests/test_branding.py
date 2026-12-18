# SPDX-License-Identifier: AGPL-3.0-only
"""The active product is RideGuru; historical Git commits are out of scope."""
import re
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
            if any(x.startswith(".") and x != ".github" or x in ("__pycache__", "node_modules") for x in rel.parts):
                continue
            if path.is_file() and path.suffix in suffixes:
                if retired.casefold() in path.read_text(encoding="utf-8").casefold():
                    violations.append(str(rel))
        self.assertEqual(violations, [])
        for page in ("web/community.html", "web/index.html"):
            self.assertEqual(visible_heading(root / page), "RideGuru", page)


def visible_heading(path):
    """The first <h1> as a reader sees it: styled spans like Ride<span>Guru</span> read as RideGuru."""
    match = re.search(r"<h1[^>]*>(.*?)</h1>", path.read_text(encoding="utf-8"), re.S)
    return re.sub(r"<[^>]+>", "", match.group(1)).strip() if match else None


if __name__ == "__main__":
    unittest.main()
