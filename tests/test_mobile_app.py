# SPDX-License-Identifier: AGPL-3.0-only
"""The phone app (mobile/) stays in step with the API contract and the web app's data."""
import importlib.util
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MOBILE = ROOT / "mobile"
CONTRACT = json.loads((ROOT / "docs" / "api" / "app-openapi.json").read_text())
SOURCES = sorted([MOBILE / "App.tsx", MOBILE / "index.ts", *(MOBILE / "src").rglob("*.ts*")])


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class MobileApp(unittest.TestCase):
    def test_reference_data_is_current(self):
        self.assertEqual((MOBILE / "src" / "data" / "app-data.json").read_text(), load("export_app_data").build(),
                         "Run: python scripts/export_app_data.py")

    def test_generated_types_cover_the_contract(self):
        types = (MOBILE / "src" / "api" / "schema.d.ts").read_text()
        for path in CONTRACT["paths"]:
            self.assertIn(f'"{path}": {{', types, "Run: cd mobile && npm run gen:api")
        for name, schema in CONTRACT["components"]["schemas"].items():
            block = re.search(r"\n        %s: \{(.*?)\n        \};" % name, types, re.S)
            self.assertIsNotNone(block, name)
            for prop in schema.get("properties", {}):
                self.assertRegex(block.group(1), r"\b%s\??:" % prop, f"{name}.{prop}: run npm run gen:api")

    def test_every_call_is_in_the_contract(self):
        calls = set()
        for file in SOURCES:
            if file.name.endswith(".d.ts"):
                continue
            for method, path in re.findall(r'\bapi\.(get|post|geo)(?:<[^>]*>)?\(\s*"([^"]+)"', file.read_text()):
                calls.add(("GET" if method == "geo" else method.upper(), path))
        self.assertGreater(len(calls), 20)
        ops = {(m.upper(), p) for p, methods in CONTRACT["paths"].items() for m in methods}
        self.assertLessEqual(calls, ops, calls - ops)

    def test_sources_are_licensed_and_self_contained(self):
        for file in SOURCES:
            if file.name.endswith(".d.ts"):
                continue
            text = file.read_text()
            self.assertTrue(text.startswith("// SPDX-License-Identifier: AGPL-3.0-only"), file)
            # The one outside service: OpenStreetMap street tiles, off until the person turns them on.
            # Place search goes through our own server (GET /geo/...), never a vendor.
            # "Navigate with" links only open the driver's maps app (src/navigate.ts).
            nav = r"|www\.google\.com/maps/|maps\.apple\.com/|waze\.com/" if file.name == "navigate.ts" else ""
            self.assertNotRegex(text, r"https?://(?!127\.0\.0\.1|192\.168\.|tile\.openstreetmap\.org/" + nav + ")", f"{file}: no outside services")
        geo = (MOBILE / "src" / "geo.ts").read_text()
        self.assertIn('return v === "on" && !', geo)
        self.assertIn('let modeMemory: MapMode = "off";', geo)
        self.assertIn('export type MapMode = "off" | "local" | "on";', geo)
        self.assertIn('return modeMemory;', geo)
        package = json.loads((MOBILE / "package.json").read_text())
        self.assertEqual(package["license"], "AGPL-3.0-only")
        self.assertFalse((MOBILE / "LICENSE").exists())

    def test_build_output_is_not_committed(self):
        ignore = (MOBILE / ".gitignore").read_text().split()
        for entry in ("node_modules/", "dist/", ".expo/", "!src/data/"):
            self.assertIn(entry, ignore)

    def test_relay_is_local_unless_asked(self):
        relay = (ROOT / "scripts" / "mobile_web.py").read_text()
        self.assertIn('("0.0.0.0" if lan else "127.0.0.1", port)', relay)
        self.assertIn('if target.hostname not in ("127.0.0.1", "localhost")', relay)


if __name__ == "__main__":
    unittest.main()
