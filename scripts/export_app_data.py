# SPDX-License-Identifier: AGPL-3.0-only
"""Copy the reference data embedded in web/app.html into the mobile app.

web/app.html's data blocks are already checked against the backend by
tests/test_rider_driver_app.py; tests/test_mobile_app.py checks this copy
against them, so the web and phone apps can't drift apart.

    python scripts/export_app_data.py          # rewrite mobile/src/data/app-data.json
    python scripts/export_app_data.py --check  # exit 1 if it is stale
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "mobile" / "src" / "data" / "app-data.json"
BLOCKS = {"routes": "routes-data", "capacity": "capacity-data", "help": "help-data",
          "places": "places-data", "cityRoutes": "city-routes-data", "points": "points-data",
          "es": "es-data"}


def build():
    html = (ROOT / "web" / "app.html").read_text()
    data = {}
    for key, block in BLOCKS.items():
        match = re.search(r'<script type="application/json" id="%s">(.*?)</script>' % block, html, re.S)
        data[key] = json.loads(match.group(1))
    return json.dumps(data, indent=1, ensure_ascii=False) + "\n"


def main():
    text = build()
    if "--check" in sys.argv:
        ok = OUT.exists() and OUT.read_text() == text
        print("App data is up to date." if ok else f"{OUT.relative_to(ROOT)} is stale. Run: python scripts/export_app_data.py")
        return 0 if ok else 1
    OUT.write_text(text)
    print(f"Wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
