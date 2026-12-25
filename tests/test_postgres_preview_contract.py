# SPDX-License-Identifier: AGPL-3.0-only
"""Pure contract tests; no service/network claim."""
from datetime import timezone
import json
from secrets import token_hex
import unittest
from uuid import uuid4

from backend.postgres_protected_preview import (FIXTURE_ROLES, STAFF_FIXTURE_ROLES, PreviewSettings, PreviewStartupError,
                                                parse_preview_command)
from backend.postgres_reservations import ReservationError


class PreviewCommandContractTests(unittest.TestCase):
    def err(self, code, action, fields):
        with self.assertRaises(ReservationError) as ex:
            parse_preview_command(action, fields)
        self.assertEqual(ex.exception.code, code)

    def test_only_exact_actions_and_fields(self):
        ride = str(uuid4())
        self.assertEqual(parse_preview_command("discover", {"ride_id": ride, "version": 1, "limit": 1}),
                         (ride, 1, 1))
        for action in ("migrate", "provision_test_account", "record_capture", "__dict__", None, []):
            self.err("UNKNOWN_ACTION", action, {})
        for bad in ({"ride_id": ride, "version": 1, "limit": 1, "driver_id": str(uuid4())},
                    {"ride_id": ride, "version": 1, "limit": 1, "token": "caller"},
                    {"ride_id": ride, "version": 1, "limit": 1, "synthetic": False},
                    {"ride_id": ride, "version": 1}, []):
            self.err("INVALID_FIELDS", "discover", bad)

    def test_decline_and_status_are_exact_role_bound_command_shapes(self):
        fields={"key":str(uuid4()),"ride_id":str(uuid4()),"version":1}
        self.assertEqual(parse_preview_command("decline_invitation",fields),
                         (fields["key"],fields["ride_id"],1))
        self.assertEqual(parse_preview_command("driver_online_status",{}),())
        for field in ("actor","driver_id","role","epoch","location","token"):
            self.err("INVALID_FIELDS","decline_invitation",{**fields,field:"driver"})
            self.err("INVALID_FIELDS","driver_online_status",{field:"driver"})
        self.err("INVALID_NUMBER","decline_invitation",{**fields,"version":True})

    def test_fixture_dropoff_and_readiness_exact_fields(self):
        fields={"key":str(uuid4()),"ride_id":str(uuid4()),"version":1}
        self.assertEqual(parse_preview_command("set_dropoff",{**fields,"dropoff":"Katy"}),
                         (fields["key"],fields["ride_id"],1,"Katy"))
        self.assertEqual(parse_preview_command("set_readiness",{**fields,"state":"AT_CAR"}),
                         (fields["key"],fields["ride_id"],1,"AT_CAR"))
        for bad in ("42 Example Street",{"lat":1,"lon":2},None,""):
            self.err("INVALID_FIELDS","set_dropoff",{**fields,"dropoff":bad})
        for bad in ("ARRIVED","UNKNOWN","STARTED",True,None):
            self.err("INVALID_FIELDS","set_readiness",{**fields,"state":bad})
        for extra in ("actor","driver_id","reservation_id","role","phone","pin"):
            self.err("INVALID_FIELDS","set_readiness",{**fields,"state":"AT_CAR",extra:"x"})
            self.err("INVALID_FIELDS","set_dropoff",{**fields,"dropoff":"Katy",extra:"x"})

    def test_driver_current_rides_bounded_and_actor_from_session_only(self):
        self.assertEqual(parse_preview_command("driver_current_rides", {"limit":32}), (32,))
        for limit in (0, 33, True, "1"):
            self.err("INVALID_NUMBER", "driver_current_rides", {"limit":limit})
        for body in ({}, {"limit":1,"driver_id":str(uuid4())},
                     {"limit":1,"include_history":True}):
            self.err("INVALID_FIELDS", "driver_current_rides", body)

    def test_driver_dashboard_exact_actorless_fields_and_cursor(self):
        action = "driver_dashboard"
        self.assertEqual(parse_preview_command(action, {"closed_limit":1,"closed_before":None}), (1,None))
        cursor = "2030-01-01T00:00:00+00:00|" + str(uuid4())
        self.assertEqual(parse_preview_command(action, {"closed_limit":50,"closed_before":cursor}), (50,cursor))
        for bad in (0, 51, True, "10"):
            self.err("INVALID_NUMBER",action,{"closed_limit":bad,"closed_before":None})
        for bad in ("", "bad", str(uuid4()), "2030-01-01T00:00:00|" + str(uuid4()), True, "a"*81):
            self.err("INVALID_CURSOR",action,{"closed_limit":1,"closed_before":bad})
        for extra in ("driver_id", "role", "include_payments", "actor", "token"):
            self.err("INVALID_FIELDS",action,{"closed_limit":1,"closed_before":None,extra:"driver"})
        self.err("INVALID_FIELDS",action,{"closed_limit":1})

    def test_business_actions_exact_fields_and_strict_scalar_types(self):
        key, rider, driver, proposal, ride = (str(uuid4()) for _ in range(5))
        settings = {"name":"Synthetic rides","booking_days":7,"notice_minutes":30,
                    "buffer_minutes":0,"max_rides_per_day":10,"marketplace":"FILL_GAPS",
                    "workdays":[6,1],"day_start":"07:00","day_end":"21:00"}
        cases = {
            "business":{},"configure":{"key":key,"expected_version":0,"body":settings},
            "issue_code":{"key":key,"hours":24},"customers":{"limit":1,"after":None},
            "remove_customer":{"key":key,"rider":rider,"expected_version":1},
            "set_note":{"key":key,"rider":rider,"expected_version":1,"note":""},
            "propose":{"key":key,"rider":rider,"start":"2030-01-01T12:00:00-06:00",
                       "end":"2030-01-01T13:00:00-06:00","seats":2,"fare_cents":7600},
            "withdraw":{"key":key,"proposal":proposal,"version":1},
            "upcoming":{"limit":1},"proposals":{},
            "join":{"key":key,"code":"RG-ABCDEFGHJK","consent":True},
            "leave":{"key":key,"driver":driver},
            "prefer":{"key":key,"ride":ride,"version":1,"driver":driver,"policy":"ONLY"},
            "answer":{"key":key,"proposal":proposal,"version":1,"accept":False},
            "my_drivers":{},"passenger_proposals":{},
        }
        for action, fields in cases.items():
            with self.subTest(action=action):
                self.assertEqual(len(parse_preview_command(action,fields)),len(fields))
                for extra in ("role","actor","token","driver_id","payment_status"):
                    self.err("INVALID_FIELDS",action,{**fields,extra:"spoofed"})
                if fields:
                    self.err("INVALID_FIELDS",action,{k:v for k,v in fields.items() if k!=next(iter(fields))})
        self.assertEqual(parse_preview_command("configure",cases["configure"])[2]["workdays"],[1,6])
        self.assertEqual(parse_preview_command("customers",{"limit":50,"after":rider}),(50,rider))
        for invalid in ({"workdays":[[]]}, {"workdays":[True]}, {"workdays":[]}, {"workdays":[1,1]},
                        {"marketplace":"ALL"}, {"booking_days":True}, {"name":"x"},
                        {"unknown":"field"}):
            self.err("INVALID_SETTINGS","configure",{**cases["configure"],"body":{**settings,**invalid}})
        for action, field in (("join","consent"),("answer","accept")):
            for bad in (1,"true",None,[]):
                self.err("INVALID_CHOICE",action,{**cases[action],field:bad})
        for action, field, invalid in (("configure","expected_version",-1),("issue_code","hours",169),
                                        ("customers","limit",51),("upcoming","limit",True),
                                        ("withdraw","version",0),("propose","fare_cents",0),
                                        ("propose","seats",7)):
            self.err("INVALID_NUMBER",action,{**cases[action],field:invalid})
        self.err("INVALID_NOTE","set_note",{**cases["set_note"],"note":"x"*201})
        self.err("INVALID_POLICY","prefer",{**cases["prefer"],"policy":"ANY"})
        self.err("INVALID_ID","customers",{**cases["customers"],"after":"not-an-id"})
        self.err("INVALID_TIME","propose",{**cases["propose"],"start":"2030-01-01T12:00:00"})
        self.err("UNKNOWN_ACTION","_business",{})

    def test_aware_time_and_bounded_numbers(self):
        req = {"key": str(uuid4()), "start": "2030-01-01T12:00:00-06:00",
               "end": "2030-01-01T13:00:00-06:00", "seats": 2}
        _, start, end, seats = parse_preview_command("request", req)
        self.assertEqual((start.hour, end.hour, seats, start.tzinfo), (18, 19, 2, timezone.utc))
        self.err("INVALID_TIME", "request", {**req, "start":"2030-01-01T12:00:00"})
        self.err("INVALID_TIME", "request", {**req, "end":"bad"})
        self.err("INVALID_NUMBER", "request", {**req, "seats":True})
        self.err("INVALID_NUMBER", "request", {**req, "seats":7})

    def test_only_server_catalog_and_no_gps_or_payment_evidence(self):
        self.assertEqual(parse_preview_command("publish_catalog", {"location":"IAH", "epoch":1}),
                         ("IAH", 1))
        self.err("INVALID_FIELDS", "publish_catalog", {"location":"IAH", "epoch":1, "lat":29.9})
        self.err("INVALID_FIELDS", "publish_catalog", {"location":"arbitrary address", "epoch":1})
        self.err("INVALID_FIELDS", "reserve", {"key":str(uuid4()), "ride_id":str(uuid4()),
                 "version":1, "offer_id":str(uuid4()), "authorized":True})
        self.err("INVALID_PIN", "start_ride", {"key":str(uuid4()), "ride_id":str(uuid4()),
                 "version":4, "pin":"１２３４５６"})

    def test_capture_is_not_a_client_command_or_field(self):
        complete = {"key":str(uuid4()), "ride_id":str(uuid4()), "version":5}
        self.assertEqual(parse_preview_command("complete_ride",complete),
                         (complete["key"],complete["ride_id"],5))
        for field,value in (("capture_reference",str(uuid4())),("amount_cents",7500),
                            ("currency","USD"),("payment_status","CAPTURED_TEST"),
                            ("captured_at","2030-01-01T18:00:00Z")):
            self.err("INVALID_FIELDS","complete_ride",{**complete,field:value})
        for action in ("authorize_test","capture_test","record_payment"):
            self.err("UNKNOWN_ACTION",action,{})

    def test_staff_actions_enforce_exact_fields_and_nested_types(self):
        cases = {
            "staff_session": {}, "ops_overview": {}, "ops_attention": {"limit": 10},
            "ops_rides": {"filters": {}, "limit": 10, "before": None},
            "ops_ride": {"ride_id": str(uuid4())},
            "ops_drivers": {"filters": {"eligible": True}, "limit": 10, "after": None},
            "ops_riders": {"filters": None, "limit": 10, "after": None},
            "staff_roster": {"limit": 10, "after": None},
            "staff_audit": {"limit": 10, "before": None, "target": None},
            "support_queue": {"filters": {"owner": "me", "overdue": False}, "limit": 10, "offset": 0},
            "support_detail": {"case_id": str(uuid4())},
            "compliance_holds": {"driver": None, "active_only": True, "limit": 10},
            "finance_summary": {"query": {}}, "finance_rides": {"query": {"limit": 10}},
            "finance_drivers": {"query": None}, "finance_exceptions": {"query": {"status": "OPEN"}},
        }
        for action, fields in cases.items():
            self.assertEqual(len(parse_preview_command(action, fields)), len(fields))
            self.err("INVALID_FIELDS", action, {**fields, "caps": ["finance.read"]})
        self.err("INVALID_FILTER", "ops_rides", {**cases["ops_rides"], "filters": {"role": "LEAD"}})
        self.err("INVALID_NUMBER", "finance_rides", {"query": {"offset": "1"}})
        self.err("INVALID_PERIOD", "finance_summary", {"query": {"from": "2030-02-30"}})
        self.err("INVALID_CHOICE", "support_queue", {**cases["support_queue"], "filters": {"overdue": "false"}})
        self.err("UNKNOWN_ACTION", "finance_export", {"query": {}})


def preview_env(schema="rg_test_preview_example"):
    return {
        "STAGING_DATA_PROFILE":"postgres-core-test",
        "STAGING_MODE":"local",
        "STAGING_PG_DSN":"postgresql://rideguru_test:example@127.0.0.1/rideguru_test",
        "STAGING_PG_SCHEMA":schema,
        "STAGING_PG_REDIS_PORT":"6379",
        "STAGING_PG_REDIS_PASSWORD":token_hex(24),
        "STAGING_PG_PICKUP_KEY":token_hex(32),
        "STAGING_PG_TEST_PASSWORDS":json.dumps({name:token_hex(24) for name in FIXTURE_ROLES}),
    }


class PreviewStartupContractTests(unittest.TestCase):
    def test_exact_server_profile(self):
        env = preview_env()
        conf = PreviewSettings.load(env)
        self.assertEqual(conf.schema,"rg_test_preview_example")
        self.assertEqual(conf.redis_port,6379)
        self.assertEqual(set(conf.passwords),set(FIXTURE_ROLES))
        self.assertNotIn(conf.dsn,repr(conf))
        self.assertNotIn(conf.redis_password,repr(conf))
        self.assertNotIn(conf.pickup_key.hex(),repr(conf))

    def test_reject_mode_credentials_and_scope_conflicts(self):
        env = preview_env()
        for overrides in (
            {"STAGING_DATA_PROFILE":"sqlite"}, {"RIDEGURU_MODE":"PRODUCTION"},
            {"RIDEGURU_MODE":"STAGING"}, {"STAGING_MODE":"https-proxy"},
            {"STAGING_MODE":"container-local"}, {"STAGING_RELEASE_APPROVED":"reviewed-protected-preview"},
            {"STAGING_PROXY_CIDR":"127.0.0.1/32"}, {"STAGING_DATA_DIR":"/data"},
            {"STAGING_TEST_PASSWORDS":"{}"}, {"PGHOSTADDR":"127.0.0.1"},
            {"STAGING_PG_SCHEMA":"rg_test_other"}, {"STAGING_PG_SCHEMA":"public"},
            {"STAGING_PG_REDIS_PORT":"0"}, {"STAGING_PG_REDIS_PORT":"65536"},
            {"STAGING_PG_PICKUP_KEY":"short"}, {"STAGING_PG_TEST_PASSWORDS":"{}"},
            {"STAGING_PG_TEST_PASSWORDS":json.dumps(dict.fromkeys(FIXTURE_ROLES,"same"*8))},
        ):
            with self.subTest(keys=list(overrides)), self.assertRaises(PreviewStartupError):
                PreviewSettings.load({**env,**overrides})
        for key in env:
            if key == "STAGING_MODE":
                continue
            with self.subTest(missing=key), self.assertRaises(PreviewStartupError):
                PreviewSettings.load({k:v for k,v in env.items() if k != key})

    def test_connector_profile_still_not_https_approved(self):
        env = {**preview_env(),"STAGING_MODE":"container-local","STAGING_LOCAL_PORT_ONLY":"yes"}
        self.assertEqual(PreviewSettings.load(env).schema,"rg_test_preview_example")

    def test_staff_fixture_credentials_are_separate_and_opt_in(self):
        env = preview_env()
        self.assertEqual(dict(PreviewSettings.load(env).staff_passwords), {})
        passwords = {name: token_hex(24) for name in STAFF_FIXTURE_ROLES}
        key = "STAGING_PG_STAFF_TEST_PASSWORDS"
        settings = PreviewSettings.load({**env, key: json.dumps(passwords)})
        self.assertEqual(dict(settings.staff_passwords), passwords)
        for invalid in ({}, {**passwords, "staff_lead": passwords["staff_support"]},
                        {**passwords, "staff_lead": json.loads(env["STAGING_PG_TEST_PASSWORDS"])["rider_one"]},
                        {**passwords, "extra_staff": token_hex(24)}):
            with self.assertRaises(PreviewStartupError):
                PreviewSettings.load({**env, key: json.dumps(invalid)})


class StagingProfileSelectorTests(unittest.TestCase):
    def test_default_and_explicit_selection_fail_closed(self):
        from staging import data_profile
        self.assertEqual(data_profile({}),"sqlite")
        self.assertEqual(data_profile({"STAGING_DATA_PROFILE":"sqlite"}),"sqlite")
        self.assertEqual(data_profile(preview_env()),"postgres-core-test")
        for env in ({"STAGING_DATA_PROFILE":"postgres"},
                    {"STAGING_PG_SCHEMA":"rg_test_preview_example"},
                    {"STAGING_DATA_PROFILE":"sqlite","STAGING_PG_REDIS_PORT":"6379"}):
            with self.assertRaises(ValueError):
                data_profile(env)
