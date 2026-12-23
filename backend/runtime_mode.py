# SPDX-License-Identifier: AGPL-3.0-only
"""Server-side composition contract, not a runtime or release authorization.

Only a trusted composition root may declare adapters and credential realms.
Declarations are design constraints, NOT proof of credential isolation,
service readiness, real provider behavior, identity or release approval.
Existing demo/pilot/staging entrypoints are intentionally untouched (#177).
"""
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType


class RuntimeMode(Enum):
    DEMO = "DEMO"
    STAGING = "STAGING"
    PRODUCTION = "PRODUCTION"


class Realm(Enum):
    LOCAL = "LOCAL"  # standalone disposable demo resources
    TEST = "TEST"  # isolated service/database/identity/provider sandbox
    LIVE = "LIVE"  # independently verified production resources


class Component(Enum):
    BOOKING_STORE = "BOOKING_STORE"
    PRESENCE = "PRESENCE"
    IDENTITY = "IDENTITY"
    ELIGIBILITY = "ELIGIBILITY"
    PAYMENTS = "PAYMENTS"
    LOCATION = "LOCATION"
    ROUTING = "ROUTING"
    NOTIFICATIONS = "NOTIFICATIONS"


class AdapterKind(Enum):
    SQLITE = "SQLITE"
    POSTGRESQL = "POSTGRESQL"
    MEMORY_PRESENCE = "MEMORY_PRESENCE"
    REDIS_GEO = "REDIS_GEO"
    FIXTURE_IDENTITY = "FIXTURE_IDENTITY"
    VERIFIED_IDENTITY = "VERIFIED_IDENTITY"
    FIXTURE_ELIGIBILITY = "FIXTURE_ELIGIBILITY"
    VERIFICATION_PROVIDER = "VERIFICATION_PROVIDER"
    SIMULATED_PAYMENT = "SIMULATED_PAYMENT"
    PAYMENT_PROVIDER = "PAYMENT_PROVIDER"
    SIMULATED_LOCATION = "SIMULATED_LOCATION"
    AUTHORIZED_DEVICE_LOCATION = "AUTHORIZED_DEVICE_LOCATION"
    CATALOG_ROUTING = "CATALOG_ROUTING"
    ROUTING_ENGINE = "ROUTING_ENGINE"
    LOCAL_NOTIFICATIONS = "LOCAL_NOTIFICATIONS"
    NOTIFICATION_PROVIDER = "NOTIFICATION_PROVIDER"


class RuntimeConfigurationError(ValueError):
    """Bounded errors; no environment values or provider secrets included."""

    def __init__(self, code, component=None):
        self.code = code
        self.component = component
        super().__init__(code if component is None else f"{code}: {component.value}")


@dataclass(frozen=True, slots=True)
class AdapterDeclaration:
    component: Component
    kind: AdapterKind
    realm: Realm

    def __post_init__(self):
        if (type(self.component) is not Component or type(self.kind) is not AdapterKind
                or type(self.realm) is not Realm):
            raise RuntimeConfigurationError("INVALID_ADAPTER_DECLARATION")


# The staging and production targets require the same service categories and
# real integration kinds. Only isolated test resources and simulated location
# sources differ (production requires consented, authorized device observations).
# No fixture account, simulated payment or local database on either parity path.
_DEMO = MappingProxyType({
    Component.BOOKING_STORE: frozenset({AdapterKind.SQLITE}),
    Component.PRESENCE: frozenset({AdapterKind.MEMORY_PRESENCE}),
    Component.IDENTITY: frozenset({AdapterKind.FIXTURE_IDENTITY}),
    Component.ELIGIBILITY: frozenset({AdapterKind.FIXTURE_ELIGIBILITY}),
    Component.PAYMENTS: frozenset({AdapterKind.SIMULATED_PAYMENT}),
    Component.LOCATION: frozenset({AdapterKind.SIMULATED_LOCATION}),
    Component.ROUTING: frozenset({AdapterKind.CATALOG_ROUTING}),
    Component.NOTIFICATIONS: frozenset({AdapterKind.LOCAL_NOTIFICATIONS}),
})
_PARITY = MappingProxyType({
    Component.BOOKING_STORE: frozenset({AdapterKind.POSTGRESQL}),
    Component.PRESENCE: frozenset({AdapterKind.REDIS_GEO}),
    Component.IDENTITY: frozenset({AdapterKind.VERIFIED_IDENTITY}),
    Component.ELIGIBILITY: frozenset({AdapterKind.VERIFICATION_PROVIDER}),
    Component.PAYMENTS: frozenset({AdapterKind.PAYMENT_PROVIDER}),
    Component.LOCATION: frozenset({AdapterKind.AUTHORIZED_DEVICE_LOCATION}),
    Component.ROUTING: frozenset({AdapterKind.ROUTING_ENGINE}),
    Component.NOTIFICATIONS: frozenset({AdapterKind.NOTIFICATION_PROVIDER}),
})
_STAGING = MappingProxyType({**_PARITY, Component.LOCATION: frozenset({
    AdapterKind.SIMULATED_LOCATION, AdapterKind.AUTHORIZED_DEVICE_LOCATION})})
_POLICY = MappingProxyType({
    RuntimeMode.DEMO: (Realm.LOCAL, _DEMO),
    RuntimeMode.STAGING: (Realm.TEST, _STAGING),
    RuntimeMode.PRODUCTION: (Realm.LIVE, _PARITY),
})


def load_mode(server_environment: Mapping[str, str]) -> RuntimeMode:
    """Read once from a trusted server environment, never request data.

    No implicit/default mode and no case or whitespace normalization. The
    composition root must supply the process environment, not a client map.
    """
    if not isinstance(server_environment, Mapping):
        raise RuntimeConfigurationError("INVALID_SERVER_ENVIRONMENT")
    value = server_environment.get("RIDEGURU_MODE")
    if value is None:
        raise RuntimeConfigurationError("MODE_REQUIRED")
    if type(value) is not str:
        raise RuntimeConfigurationError("INVALID_MODE")
    try:
        return RuntimeMode(value)
    except ValueError:
        raise RuntimeConfigurationError("INVALID_MODE") from None


def validate_declarations(mode: RuntimeMode, adapters: tuple[AdapterDeclaration, ...]) -> None:
    """Pure policy check, including hypothetical production declarations.

    Does not open connections, check credentials, approve startup or construct
    providers. Role/kind/realm choices must be made by trusted server adapter
    factories; accepting arbitrary client claims here would be unsafe.
    """
    if type(mode) is not RuntimeMode:
        raise RuntimeConfigurationError("INVALID_MODE")
    if type(adapters) is not tuple:
        raise RuntimeConfigurationError("INVALID_ADAPTER_COLLECTION")
    realm, required = _POLICY[mode]
    seen = set()
    for declaration in adapters:
        if type(declaration) is not AdapterDeclaration:
            raise RuntimeConfigurationError("INVALID_ADAPTER_DECLARATION")
        component = declaration.component
        if component in seen:
            raise RuntimeConfigurationError("DUPLICATE_COMPONENT", component)
        seen.add(component)
        if declaration.realm is not realm:
            raise RuntimeConfigurationError("WRONG_RESOURCE_REALM", component)
        if declaration.kind not in required[component]:
            raise RuntimeConfigurationError("INCOMPATIBLE_ADAPTER", component)
    for component in Component:
        if component not in seen:
            raise RuntimeConfigurationError("MISSING_COMPONENT", component)


@dataclass(frozen=True, slots=True)
class RuntimePlan:
    """Validated non-live declaration plan; not a running application."""

    mode: RuntimeMode
    adapters: tuple[AdapterDeclaration, ...]

    def __post_init__(self):
        validate_declarations(self.mode, self.adapters)
        # This increment has no production service composition. A flag,
        # environment variable, or all-live declarations cannot enable it.
        if self.mode is RuntimeMode.PRODUCTION:
            raise RuntimeConfigurationError("PRODUCTION_RUNTIME_UNAVAILABLE")


def prepare_runtime(server_environment: Mapping[str, str], *,
                    adapters: tuple[AdapterDeclaration, ...]) -> RuntimePlan:
    """Validate startup declarations before creating clients/binding a port.

    No request-mode argument, release override, or fallback. Current servers
    do not call this foundation yet; a separate integration must do so before
    opening connections or serving traffic, and verify actual readiness.
    """
    return RuntimePlan(load_mode(server_environment), adapters)
