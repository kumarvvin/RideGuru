# SPDX-License-Identifier: AGPL-3.0-only
"""Contract tests only; no actual provider/credential/network interaction."""
from dataclasses import FrozenInstanceError, replace
import unittest

from backend.runtime_mode import (AdapterDeclaration, AdapterKind as Kind,
                                  Component, Realm, RuntimeConfigurationError,
                                  RuntimeMode, RuntimePlan, load_mode,
                                  prepare_runtime, validate_declarations)


DEMO = (
    (Component.BOOKING_STORE, Kind.SQLITE),
    (Component.PRESENCE, Kind.MEMORY_PRESENCE),
    (Component.IDENTITY, Kind.FIXTURE_IDENTITY),
    (Component.ELIGIBILITY, Kind.FIXTURE_ELIGIBILITY),
    (Component.PAYMENTS, Kind.SIMULATED_PAYMENT),
    (Component.LOCATION, Kind.SIMULATED_LOCATION),
    (Component.ROUTING, Kind.CATALOG_ROUTING),
    (Component.NOTIFICATIONS, Kind.LOCAL_NOTIFICATIONS),
)
PARITY = (
    (Component.BOOKING_STORE, Kind.POSTGRESQL),
    (Component.PRESENCE, Kind.REDIS_GEO),
    (Component.IDENTITY, Kind.VERIFIED_IDENTITY),
    (Component.ELIGIBILITY, Kind.VERIFICATION_PROVIDER),
    (Component.PAYMENTS, Kind.PAYMENT_PROVIDER),
    (Component.LOCATION, Kind.AUTHORIZED_DEVICE_LOCATION),
    (Component.ROUTING, Kind.ROUTING_ENGINE),
    (Component.NOTIFICATIONS, Kind.NOTIFICATION_PROVIDER),
)


def declarations(pairs, realm):
    return tuple(AdapterDeclaration(role, kind, realm) for role, kind in pairs)


def change(items, component, **changes):
    return tuple(replace(item, **changes) if item.component is component else item
                 for item in items)


class RuntimeModeTest(unittest.TestCase):
    def setUp(self):
        self.demo = declarations(DEMO, Realm.LOCAL)
        self.stage = declarations(PARITY, Realm.TEST)
        self.live = declarations(PARITY, Realm.LIVE)

    def assert_rejected(self, code, function, *args, component=None, **kwargs):
        with self.assertRaises(RuntimeConfigurationError) as error:
            function(*args, **kwargs)
        self.assertEqual(error.exception.code, code)
        self.assertIs(error.exception.component, component)
        return error.exception

    def test_exact_mode_names_only(self):
        for mode in RuntimeMode:
            with self.subTest(mode=mode):
                self.assertIs(load_mode({"RIDEGURU_MODE": mode.value}), mode)
        for value in ("", "demo", " STAGING", "PRODUCTION\n", "test", True, 1, [], RuntimeMode.DEMO):
            with self.subTest(value=value):
                self.assert_rejected("INVALID_MODE", load_mode, {"RIDEGURU_MODE": value})
        for env in ({}, {"RIDEGURU_MODE": None}, {"MODE": "DEMO"}, {"STAGING_MODE": "local"}):
            self.assert_rejected("MODE_REQUIRED", load_mode, env)
        self.assert_rejected("INVALID_SERVER_ENVIRONMENT", load_mode, None)

    def test_demo_plan_is_immutable_and_isolated(self):
        env = {"RIDEGURU_MODE": "DEMO"}
        plan = prepare_runtime(env, adapters=self.demo)
        self.assertIs(plan.mode, RuntimeMode.DEMO)
        self.assertEqual(plan.adapters, self.demo)
        env["RIDEGURU_MODE"] = "PRODUCTION"
        self.assertIs(plan.mode, RuntimeMode.DEMO)
        with self.assertRaises(FrozenInstanceError):
            plan.mode = RuntimeMode.PRODUCTION
        with self.assertRaises(FrozenInstanceError):
            plan.adapters[0].realm = Realm.LIVE
        with self.assertRaises(TypeError):
            plan.adapters[0] = self.live[0]

    def test_staging_requires_parity_services_and_test_realms(self):
        plan = prepare_runtime({"RIDEGURU_MODE": "STAGING"}, adapters=self.stage)
        self.assertIs(plan.mode, RuntimeMode.STAGING)
        self.assertEqual(plan.adapters, self.stage)
        simulated = change(self.stage, Component.LOCATION, kind=Kind.SIMULATED_LOCATION)
        self.assertEqual(prepare_runtime({"RIDEGURU_MODE": "STAGING"}, adapters=simulated).adapters, simulated)
        # The device declaration proves nothing about whether coordinates are
        # authorized. This pure test passes no coordinates and opens no service.

    def test_no_launch_even_with_all_live_declarations_and_fake_release_flags(self):
        self.assertIsNone(validate_declarations(RuntimeMode.PRODUCTION, self.live))
        self.assert_rejected("PRODUCTION_RUNTIME_UNAVAILABLE", prepare_runtime, {
            "RIDEGURU_MODE": "PRODUCTION", "PRODUCTION_ENABLED": "true",
            "STAGING_RELEASE_APPROVED": "reviewed-protected-preview",
            "RIDEGURU_RELEASE_APPROVED": "true",
        }, adapters=self.live)
        self.assert_rejected("PRODUCTION_RUNTIME_UNAVAILABLE", RuntimePlan,
                             RuntimeMode.PRODUCTION, self.live)

    def test_every_demo_adapter_rejected_in_production_even_if_declared_live(self):
        for component, kind in DEMO:
            with self.subTest(component=component):
                wrong = change(self.live, component, kind=kind)
                self.assert_rejected("INCOMPATIBLE_ADAPTER", validate_declarations,
                                     RuntimeMode.PRODUCTION, wrong, component=component)
                self.assert_rejected("INCOMPATIBLE_ADAPTER", prepare_runtime,
                                     {"RIDEGURU_MODE": "PRODUCTION"}, adapters=wrong, component=component)

    def test_no_local_or_fixture_fallback_in_staging_except_location(self):
        for component, kind in DEMO:
            if component is Component.LOCATION:
                continue
            with self.subTest(component=component):
                wrong = change(self.stage, component, kind=kind)
                self.assert_rejected("INCOMPATIBLE_ADAPTER", RuntimePlan,
                                     RuntimeMode.STAGING, wrong, component=component)

    def test_cross_environment_resource_rejected_for_every_component(self):
        for mode, adapters, expected in ((RuntimeMode.DEMO, self.demo, Realm.LOCAL),
                                         (RuntimeMode.STAGING, self.stage, Realm.TEST),
                                         (RuntimeMode.PRODUCTION, self.live, Realm.LIVE)):
            for component in Component:
                for wrong_realm in Realm:
                    if wrong_realm is expected:
                        continue
                    with self.subTest(mode=mode, component=component, realm=wrong_realm):
                        self.assert_rejected("WRONG_RESOURCE_REALM", validate_declarations,
                                             mode, change(adapters, component, realm=wrong_realm), component=component)

    def test_missing_duplicate_and_wrong_role_for_each_component(self):
        for mode, adapters in ((RuntimeMode.DEMO, self.demo), (RuntimeMode.STAGING, self.stage),
                               (RuntimeMode.PRODUCTION, self.live)):
            for item in adapters:
                with self.subTest(mode=mode, component=item.component):
                    self.assert_rejected("MISSING_COMPONENT", validate_declarations,
                                         mode, tuple(x for x in adapters if x is not item), component=item.component)
                    self.assert_rejected("DUPLICATE_COMPONENT", validate_declarations,
                                         mode, adapters + (item,), component=item.component)
                    wrong_kind = next(x.kind for x in adapters if x.component is not item.component)
                    self.assert_rejected("INCOMPATIBLE_ADAPTER", validate_declarations,
                                         mode, change(adapters, item.component, kind=wrong_kind), component=item.component)

    def test_only_exact_typed_declarations(self):
        self.assert_rejected("INVALID_ADAPTER_DECLARATION", AdapterDeclaration,
                             "BOOKING_STORE", Kind.SQLITE, Realm.LOCAL)
        self.assert_rejected("INVALID_ADAPTER_DECLARATION", AdapterDeclaration,
                             Component.BOOKING_STORE, "SQLITE", Realm.LOCAL)
        self.assert_rejected("INVALID_ADAPTER_DECLARATION", AdapterDeclaration,
                             Component.BOOKING_STORE, Kind.SQLITE, "LOCAL")
        self.assert_rejected("INVALID_ADAPTER_DECLARATION", validate_declarations,
                             RuntimeMode.STAGING, self.stage + ({"component": "PAYMENTS"},))
        self.assert_rejected("INVALID_ADAPTER_COLLECTION", validate_declarations,
                             RuntimeMode.STAGING, list(self.stage))
        self.assert_rejected("INVALID_MODE", validate_declarations, "STAGING", self.stage)

    def test_no_request_mode_override_or_secret_values_in_errors(self):
        env = {"RIDEGURU_MODE": "STAGING", "mode": "PRODUCTION"}
        self.assertIs(prepare_runtime(env, adapters=self.stage).mode, RuntimeMode.STAGING)
        with self.assertRaises(TypeError):
            prepare_runtime(env, adapters=self.stage, request_mode="PRODUCTION")
        self.assert_rejected("MODE_REQUIRED", prepare_runtime, {"mode": "PRODUCTION"}, adapters=self.stage)
        fake_secret = "test-credential-must-not-be-logged"
        err = self.assert_rejected("INVALID_MODE", load_mode, {"RIDEGURU_MODE": fake_secret})
        self.assertNotIn(fake_secret, str(err))
        self.assertNotIn(fake_secret, repr(err))


if __name__ == "__main__":
    unittest.main()
