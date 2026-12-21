# SPDX-License-Identifier: AGPL-3.0-only
"""The app, the API contract and both local servers must agree.

docs/api/app-openapi.json (built by scripts/build_app_openapi.py) lists every
call the phone app makes. These tests read the calls straight out of
web/app.html and check them against the contract, then check that each local
server routes exactly the operations the contract says it serves.
"""
import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path

from backend import geocoding
from backend.app import Problem
from backend.community_store import SQLiteMarket

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "web" / "app.html").read_text()
CONTRACT_PATH = ROOT / "docs" / "api" / "app-openapi.json"
CONTRACT = json.loads(CONTRACT_PATH.read_text())

spec = importlib.util.spec_from_file_location("build_app_openapi", ROOT / "scripts" / "build_app_openapi.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

# Calls whose path is built from a variable rather than a string literal.
# tripTracking() sets path = "/requests/" + r.id + "/location".
DYNAMIC = {
    'path + "-consent"': "/requests/{id}/location-consent",
    'path + "-snapshot"': "/requests/{id}/location-snapshot",
    "path": "/requests/{id}/location",
    # contactBox() sets msgPath = "/requests/" + r.id + "/messages".
    "msgPath": "/requests/{id}/messages",
}
# In the contract for the native apps but not called by the web app yet.
NOT_IN_WEB_APP = {("GET", "/auth/me")}
SECRET = "synthetic-pass-0001"
PROBE_ID = "00000000-0000-4000-8000-000000000000"


def split_call(src, start):
    """Return the top-level arguments of the call whose '(' is at src[start]."""
    depth, quote, args, current, i = 0, None, [], [], start + 1
    while i < len(src):
        c = src[i]
        if quote:
            current.append(c)
            if c == "\\":
                current.append(src[i + 1])
                i += 1
            elif c == quote:
                quote = None
        elif c in "\"'`":
            quote = c
            current.append(c)
        elif c in "([{":
            depth += 1
            current.append(c)
        elif c in ")]}":
            if depth == 0:
                args.append("".join(current).strip())
                return [a for a in args if a]
            depth -= 1
            current.append(c)
        elif c == "," and depth == 0:
            args.append("".join(current).strip())
            current = []
        else:
            current.append(c)
        i += 1
    raise ValueError("unbalanced call")


def path_of(expr):
    if expr in DYNAMIC:
        return DYNAMIC[expr]
    path = re.sub(r'"\s*\+\s*[\w.]+\s*\+\s*"', "{id}", expr)
    path = re.sub(r'"\s*\+\s*[\w.]+$', "{id}\"", path)
    if not re.fullmatch(r'"/[a-z0-9/{}-]*"', path):
        raise ValueError("can't read the path of api(" + expr + ")")
    return path.strip('"')


def top_level_keys(literal):
    """Keys of a JS object literal like { a: 1, b: { c: 2 } } (top level only)."""
    if not literal.startswith("{"):
        return None
    inner = literal[1:-1]
    keys, depth, quote, token = [], 0, None, ""
    for c in inner + ",":
        if quote:
            if c == quote:
                quote = None
            continue
        if c in "\"'`":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            name = re.match(r"\s*(\.\.\.)?\s*([A-Za-z_]\w*)", token)
            if name and name.group(1):
                return None  # a spread: the keys aren't all visible here
            if name:
                keys.append(name.group(2))
            token = ""
            continue
        token += c if depth == 0 else ""
    return keys


def app_calls():
    calls = []
    for m in re.finditer(r"(?<![\w.])api\(", APP):
        if APP[m.start() - 9:m.start()] == "function ":
            continue
        args = split_call(APP, m.end() - 1)
        method = "POST" if len(args) > 1 and args[1] not in ("null", "undefined") else "GET"
        calls.append({
            "method": method,
            "path": path_of(args[0]),
            "body_keys": top_level_keys(args[1]) if len(args) > 1 else None,
            "has_key": len(args) > 2,
            "line": APP.count("\n", 0, m.start()) + 1,
        })
    return calls


def geo_calls():
    """Place search in web/app.html goes through geoFetch(`/geo/...?...`) (same origin, no auth)."""
    return [{"method": "GET", "path": m.group(1), "line": APP.count("\n", 0, m.start()) + 1}
            for m in re.finditer(r"geoFetch\(`(/geo/[a-z/]*)\?", APP)]


def contract_ops():
    for path, methods in CONTRACT["paths"].items():
        for method, op in methods.items():
            yield method.upper(), path, op


def body_schema(op):
    return op.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema", {})


class ContractFile(unittest.TestCase):
    def test_generated_file_is_current(self):
        self.assertEqual(CONTRACT_PATH.read_text(), builder.render(),
                         "Run: python scripts/build_app_openapi.py")

    def test_shape(self):
        self.assertEqual(CONTRACT["openapi"], "3.1.0")
        ids = [op["operationId"] for _, _, op in contract_ops()]
        self.assertEqual(len(ids), len(set(ids)))
        for method, path, op in contract_ops():
            self.assertTrue(set(op["x-roles"]) <= {"rider", "driver"} and op["x-roles"], path)
            self.assertTrue(set(op["x-modes"]) <= {"demo", "pilot"} and op["x-modes"], path)
            in_path = [p for p in op.get("parameters", []) if p["in"] == "path"]
            self.assertEqual("{id}" in path, bool(in_path), path)
            self.assertTrue(all(p["in"] in ("path", "query") for p in op.get("parameters", [])), path)
            self.assertEqual(method == "POST", "requestBody" in op, path)

    def test_every_reference_resolves(self):
        text = json.dumps(CONTRACT)
        for name in re.findall(r'"#/components/schemas/([A-Za-z]+)"', text):
            self.assertIn(name, CONTRACT["components"]["schemas"])

    def test_no_personal_data_fields(self):
        # One exception: phone-code sign-in takes a number, and the server accepts only
        # fictional 555-0100..0199 test numbers (tests/test_phone_sign_in.py). Nowhere else.
        contract = json.loads(json.dumps(CONTRACT))
        start = contract["paths"].pop("/auth/phone/start")["post"]["requestBody"]["content"]["application/json"]["schema"]
        self.assertEqual(start["properties"], {"phone": {"type": "string"}})
        challenge = contract["components"]["schemas"].pop("PhoneChallenge")
        self.assertEqual({k for k in challenge["properties"] if k.startswith("phone")}, {"phone_hint"})
        text = json.dumps(contract).lower()
        for word in ("phone", "email", "address", "card_number", "ssn", "license_number"):
            self.assertNotIn('"' + word, text)


class AppMatchesContract(unittest.TestCase):
    def setUp(self):
        self.calls = app_calls()
        self.geo = geo_calls()
        self.ops = {(m, p): op for m, p, op in contract_ops()}

    def test_every_app_call_is_in_the_contract(self):
        for call in self.calls:
            self.assertIn((call["method"], call["path"]), self.ops, f"web/app.html line {call['line']}")

    def test_place_search_calls_are_in_the_contract(self):
        self.assertEqual({c["path"] for c in self.geo}, {"/geo/api/", "/geo/reverse"})
        for call in self.geo:
            self.assertIn((call["method"], call["path"]), self.ops, f"web/app.html line {call['line']}")
        # Nothing on the page talks to a map vendor directly (CSP connect-src is 'self').
        self.assertNotIn("photon.komoot.io", APP)
        self.assertNotIn("nominatim.openstreetmap.org", APP)

    def test_every_contract_operation_is_used(self):
        used = {(c["method"], c["path"]) for c in self.calls + self.geo}
        self.assertEqual(set(self.ops) - used, NOT_IN_WEB_APP)

    def test_app_sends_only_fields_the_contract_declares(self):
        for call in self.calls:
            if not call["body_keys"]:
                continue
            schema = body_schema(self.ops[(call["method"], call["path"])])
            declared = set(schema.get("properties", {}))
            sent = set(call["body_keys"]) | ({"request_id"} if call["has_key"] else set())
            self.assertLessEqual(sent, declared, f"web/app.html line {call['line']} {call['path']}")
            self.assertLessEqual(set(schema.get("required", [])), sent,
                                 f"web/app.html line {call['line']} {call['path']} misses a required field")

    def test_booking_command_matches_the_contract(self):
        """/itineraries is sent as { request_id, ...command }; check how command is built."""
        # Two booking screens: "Where to?" (any two points) and the test-place form (place IDs).
        schema = body_schema(self.ops[("POST", "/itineraries")])
        sent, at = set(), 0
        for _ in range(2):
            start = APP.index("const command = {", at)
            keys = set(top_level_keys(APP[start + len("const command = "):APP.index("};", start) + 1]))
            self.assertLessEqual(keys | {"request_id"}, set(schema["properties"]))
            self.assertLessEqual(set(schema["required"]), keys | {"request_id"})
            self.assertTrue({"origin_id", "destination_id"} <= keys or {"origin", "destination"} <= keys, keys)
            sent |= keys
            at = start + 1
        self.assertEqual(sent | {"request_id", "experience"}, set(schema["properties"]))
        start = APP.index("command.experience = {")
        experience = top_level_keys(APP[start + len("command.experience = "):APP.index("};", start) + 1])
        self.assertEqual(set(experience), set(CONTRACT["components"]["schemas"]["Experience"]["properties"]))

    def test_retry_keys_match(self):
        """If the contract requires request_id, the app must send an idempotency key for it."""
        for call in self.calls:
            if call["method"] != "POST" or call["path"] == "/itineraries":
                continue  # /itineraries puts request_id in the body itself
            required = body_schema(self.ops[(call["method"], call["path"])]).get("required", [])
            self.assertEqual("request_id" in required, call["has_key"], f"web/app.html line {call['line']} {call['path']}")


class ServersMatchContract(unittest.TestCase):
    """Each server routes exactly the operations the contract lists for it."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.demo = SQLiteMarket(Path(cls.tmp.name) / "demo.sqlite3", mode="demo")
        cls.pilot = SQLiteMarket(Path(cls.tmp.name) / "pilot.sqlite3", mode="pilot")
        cls.tokens = {}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def token(self, role):
        name = "contract-" + role
        self.pilot.pilot_dispatch("POST", "/auth/register", None,
                                  {"username": name + "-" + str(len(self.tokens)), "password": SECRET,
                                   "role": "passenger" if role == "rider" else "driver"})
        return self.pilot.pilot_dispatch("POST", "/auth/login", None,
                                         {"username": name + "-" + str(len(self.tokens)), "password": SECRET})[1]["token"]

    def routed(self, mode, role, method, path):
        """True unless the server answers 'no such endpoint for this identity'."""
        body = {} if method == "POST" else None
        target = path.replace("{id}", PROBE_ID)
        if path.startswith("/geo/"):
            # Both HTTP servers hand GET /geo/* to backend.geocoding before the market
            # (no sign-in). A query shorter than 3 characters and missing coordinates
            # are answered without asking any provider.
            server = (ROOT / ("community_local.py" if mode == "demo" else "pilot_local.py")).read_text()
            self.assertIn("geocoding.handle(self.path", server)
            return geocoding.handle(target, "contract-test")[0] != 404
        try:
            if mode == "demo":
                actor = ("rider-a", "passenger") if role == "rider" else ("driver-a", "driver")
                self.demo.dispatch(method, target, actor, body)
            else:
                self.pilot.pilot_dispatch(method, target, self.token(role), body)
        except Problem as problem:
            self.assertNotEqual(problem.status, 401, f"{mode} {role} {method} {path}")
            return not (problem.status == 404 and "Endpoint unavailable" in str(problem.args))
        return True

    def test_each_mode_serves_exactly_what_the_contract_says(self):
        for method, path, op in contract_ops():
            for role in op["x-roles"]:
                for mode in ("demo", "pilot"):
                    if mode == "demo" and path.startswith("/auth/"):
                        continue  # demo mode has no accounts and no auth routes at all
                    with self.subTest(method=method, path=path, role=role, mode=mode):
                        self.assertEqual(self.routed(mode, role, method, path), mode in op["x-modes"])


if __name__ == "__main__":
    unittest.main()
