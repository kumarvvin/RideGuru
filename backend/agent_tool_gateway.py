# SPDX-License-Identifier: AGPL-3.0-only
"""Default-off, internal, synthetic-only read tool boundary (#223).

Only trusted server code may construct a gateway and supply the canonical
preview adapter and session. The tool caller may choose a name and its exact
typed arguments, never a principal, credential, SQL, URL or command. Nothing
here is registered as an HTTP route or invokes a model.
"""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as ReadTimeout
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import re
from secrets import token_urlsafe
from threading import BoundedSemaphore, Event, Lock
from time import monotonic
from types import MappingProxyType
from uuid import UUID

from .pilot_accounts import token_digest
from .postgres_protected_preview import PREVIEW_PROFILE, PostgresProtectedPreview
from .postgres_reservations import ReservationError

MAX_CALLS = 4
TURN_SECONDS = 20
CALL_SECONDS = 7
RESULT_SECONDS = 5
MAX_IN_FLIGHT = 4
MAX_RESULT_BYTES = 8192
HISTORY_LIMIT = 10
OFFER_LIMIT = 10
SCHEDULE_LIMIT = 10
# Bound outstanding reads even if a canonical connection is slow to unwind
# after the caller's deadline. No queue, retry or new work on an expired turn.
_READ_SLOTS = BoundedSemaphore(MAX_IN_FLIGHT)
_PHASES = frozenset({"REQUESTED", "RESERVED_TEST", "ASSIGNED_TEST", "ARRIVED_TEST",
                     "IN_PROGRESS_TEST", "COMPLETED_TEST", "CANCELED"})
_ROLES = MappingProxyType({
    "passenger_history": "passenger",
    "passenger_ride": "passenger",
    "driver_dashboard": "driver",
})
_ALLOWED_ERRORS = frozenset({"UNAUTHENTICATED", "FORBIDDEN", "NOT_FOUND"})


class AgentGatewayError(Exception):
    """Stable error code only; never include arguments or raw exceptions."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class TrustedAgentSession:
    """Obtained by the application after its own transport/session checks.

    No model-call parser constructs this object. The canonical repository still
    authenticates the current token and role independently on every read.
    """
    profile: str
    role: str
    token: str = field(repr=False)


@dataclass(frozen=True)
class AgentObservation:
    """Short-lived advisory observation, never a capability or action receipt."""
    _wire: bytes = field(repr=False)
    _expires: float = field(repr=False)
    _closed: Event = field(repr=False)

    def model_view(self):
        remaining = int((self._expires - monotonic()) * 1000)
        if self._closed.is_set() or remaining <= 0:
            raise AgentGatewayError("RESULT_EXPIRED")
        # A fresh copy; changing it never changes the gateway or canonical state.
        view = json.loads(self._wire)
        view["valid_for_ms"] = remaining
        return view


def _bad():
    raise AgentGatewayError("INVALID_RESULT")


def _obj(value):
    if type(value) is not dict:
        _bad()
    return value


def _rows(value, maximum):
    if type(value) is not list or len(value) > maximum:
        _bad()
    return value


def _int(value, low, high):
    if type(value) is not int or not low <= value <= high:
        _bad()
    return value


def _bool(value):
    if type(value) is not bool:
        _bad()
    return value


def _phase(value):
    if type(value) is not str or value not in _PHASES:
        _bad()
    return value


def _time(value):
    if type(value) is not str or len(value) > 48:
        _bad()
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None or dt.utcoffset() is None:
            _bad()
        return dt.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError):
        _bad()


def _ride_id(value):
    if type(value) is not str or len(value) != 36:
        _bad()
    try:
        if str(UUID(value)) != value:
            _bad()
    except ValueError:
        _bad()
    return value


def _synthetic(value):
    item = _obj(value)
    if item.get("synthetic") is not True:
        _bad()
    return item


def _state(item, *, key="status"):
    return {"status": _phase(item.get(key)),
            "version": _int(item.get("version" if key == "status" else "ride_version"), 1, 2**63-1)}


class AgentToolGateway:
    """One short-lived, role-bound turn. Use from trusted application code only.

    A timed-out canonical read may still finish under its existing connection,
    statement and lock deadlines; its result is discarded. The global slot is
    retained until the read really finishes, and no subsequent call is permitted
    on that turn. This is bounded waiting, not database query cancellation.
    """

    def __init__(self, preview: PostgresProtectedPreview, session: TrustedAgentSession, *, enabled=False):
        self._preview = preview
        self._session = session
        self._enabled = enabled is True
        self._deadline = monotonic() + TURN_SECONDS
        self._closed = Event()
        self._lock = Lock()
        self._attempts = 0
        self._handles = {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        # Also invalidates previously returned observations, even while a
        # canonical read is unwinding in another thread.
        self._closed.set()

    def _context(self):
        if not self._enabled:
            raise AgentGatewayError("DISABLED")
        if self._closed.is_set() or monotonic() >= self._deadline:
            self.close()
            raise AgentGatewayError("TURN_EXPIRED")
        s = self._session
        if (type(s) is not TrustedAgentSession or type(s.profile) is not str
                or s.profile != PREVIEW_PROFILE or type(s.role) is not str
                or s.role not in ("passenger", "driver")
                or type(s.token) is not str or token_digest(s.token) is None
                or not isinstance(self._preview, PostgresProtectedPreview)):
            self.close()
            raise AgentGatewayError("INVALID_CONTEXT")
        return s

    def catalog(self):
        """Static schemas, no account information and no service call."""
        try:
            role = self._context().role
        except AgentGatewayError:
            return []
        if role == "passenger":
            return [
                {"name": "passenger_history", "arguments": {"limit": {"type": "integer", "min": 1, "max": HISTORY_LIMIT}}},
                {"name": "passenger_ride", "arguments": {"ride_handle": {"type": "string", "length": 16}}},
            ]
        return [{"name": "driver_dashboard", "arguments": {}}]

    def call(self, name, arguments):
        """Invoke a static read and return an expiring minimized observation."""
        if not self._lock.acquire(blocking=False):
            raise AgentGatewayError("BUSY")
        try:
            s = self._context()
            if self._attempts >= MAX_CALLS:
                self.close()
                raise AgentGatewayError("CALL_LIMIT")
            # Even rejected model requests use budget; no unbounded retries.
            self._attempts += 1
            if type(name) is not str or len(name) > 32 or name not in _ROLES:
                raise AgentGatewayError("UNKNOWN_TOOL")
            if _ROLES[name] != s.role:
                raise AgentGatewayError("FORBIDDEN")
            if (type(arguments) is not dict or len(arguments) > 1
                    or any(type(k) is not str for k in arguments)):
                raise AgentGatewayError("INVALID_ARGUMENTS")

            if name == "passenger_history":
                if set(arguments) != {"limit"} or type(arguments["limit"]) is not int or not 1 <= arguments["limit"] <= HISTORY_LIMIT:
                    raise AgentGatewayError("INVALID_ARGUMENTS")
                limit = arguments["limit"]
                action, body = "history", {"limit": limit}
            elif name == "passenger_ride":
                if (set(arguments) != {"ride_handle"} or type(arguments["ride_handle"]) is not str
                        or not re.fullmatch(r"[A-Za-z0-9_-]{16}", arguments["ride_handle"])):
                    raise AgentGatewayError("INVALID_ARGUMENTS")
                handle = arguments["ride_handle"]
                record = self._handles.get(handle)
                if record is None or monotonic() >= record[1]:
                    raise AgentGatewayError("HANDLE_UNAVAILABLE")
                action, body = "passenger_ride", {"ride_id": record[0]}
            else:  # driver_dashboard is the only other static tool
                if arguments:
                    raise AgentGatewayError("INVALID_ARGUMENTS")
                action, body = "driver_dashboard", {"closed_limit": 1, "closed_before": None}

            raw = self._read(action, body, s.token)
            if self._closed.is_set() or monotonic() >= self._deadline:
                self.close()
                raise AgentGatewayError("TURN_EXPIRED")
            expires = min(self._deadline, monotonic() + RESULT_SECONDS)
            if name == "passenger_history":
                data = self._history(raw, limit, expires)
            elif name == "passenger_ride":
                data = self._ride(raw, body["ride_id"])
            else:
                data = self._dashboard(raw)
            wire = json.dumps({"tool": name, "advisory_only": True, "synthetic": True,
                               "data": data}, separators=(",", ":"), allow_nan=False).encode()
            if len(wire) + 32 > MAX_RESULT_BYTES:  # include bounded valid_for_ms envelope
                self.close()
                _bad()
            return AgentObservation(wire, expires, self._closed)
        except AgentGatewayError as exc:
            if exc.code in {"INVALID_RESULT", "UNAUTHENTICATED", "UNAVAILABLE"}:
                self.close()
            raise
        finally:
            self._lock.release()

    def _read(self, action, fields, token):
        # Only the three literal call sites above can reach this method. The
        # preview rechecks ownership and current session in its actual reads.
        remaining = min(CALL_SECONDS, self._deadline - monotonic())
        if remaining <= 0:
            self.close()
            raise AgentGatewayError("TURN_EXPIRED")
        if not _READ_SLOTS.acquire(blocking=False):
            raise AgentGatewayError("BUSY")

        def do_read():
            try:
                return self._preview.execute(action, fields, token=token)
            finally:
                _READ_SLOTS.release()

        pool = None
        try:
            pool = ThreadPoolExecutor(max_workers=1)
            future = pool.submit(do_read)
        except Exception:
            _READ_SLOTS.release()
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)
            raise AgentGatewayError("UNAVAILABLE") from None
        try:
            return future.result(timeout=remaining)
        except ReadTimeout:
            self.close()
            raise AgentGatewayError("READ_TIMEOUT") from None
        except ReservationError as exc:
            # Do not expose raw database codes/details or distinguish an
            # unrecognized domain condition from unavailable.
            code = exc.code if type(exc.code) is str and exc.code in _ALLOWED_ERRORS else "UNAVAILABLE"
            if code in ("UNAUTHENTICATED", "FORBIDDEN"):
                self.close()
            raise AgentGatewayError(code) from None
        except Exception:
            raise AgentGatewayError("UNAVAILABLE") from None
        finally:
            # Don't cancel a submitted worker before its finally releases the
            # slot. It is the only task, and cannot start another task.
            pool.shutdown(wait=False)

    def _history(self, raw, limit, expires):
        entries = _rows(raw, limit)
        handles = {}
        output = []
        for row in entries:
            item = _obj(row)
            rid = _ride_id(item.get("ride_id"))
            handle = token_urlsafe(12)
            # Random handle unique to this observation, not a database ID.
            if handle in handles or handle in self._handles:
                _bad()
            handles[handle] = (rid, expires)
            output.append({"ride_handle": handle, **_state(item)})
        self._handles = handles  # a new history replaces all old handles
        return {"rides": output, "limit": limit, "page_may_be_full": len(output) == limit}

    @staticmethod
    def _ride(raw, expected_id):
        item = _synthetic(raw)
        if _ride_id(item.get("ride_id")) != expected_id:
            _bad()
        status = _state(item)
        start, end = _time(item.get("start")), _time(item.get("end"))
        if datetime.fromisoformat(start) >= datetime.fromisoformat(end):
            _bad()
        offers = _rows(item.get("offers"), 32)
        if status["status"] != "REQUESTED" and offers:
            _bad()
        prices = []
        for offer in offers[:OFFER_LIMIT]:
            offer = _obj(offer)
            if offer.get("currency") != "USD" or type(offer.get("currency")) is not str:
                _bad()
            # Quote only (not captured amount/payment evidence), no offer ID,
            # driver ID, contact, location or access capability.
            prices.append({"fare_cents": _int(offer.get("fare_cents"), 1, 1000000),
                           "currency": "USD", "expires_at": _time(offer.get("expires_at"))})
        return {**status, "start": start, "end": end,
                "seats": _int(item.get("seats"), 1, 6), "offers": prices,
                "offers_may_be_truncated": len(offers) >= 32 or len(offers) > OFFER_LIMIT}

    @staticmethod
    def _dashboard(raw):
        item = _synthetic(raw)
        profile, counts = _obj(item.get("profile")), _obj(item.get("counts"))
        schedules = _rows(item.get("schedule"), 50)
        result = []
        for row in schedules[:SCHEDULE_LIMIT]:
            row = _obj(row)
            state = _state(row, key="phase")
            start, end = _time(row.get("window_start")), _time(row.get("window_end"))
            if datetime.fromisoformat(start) >= datetime.fromisoformat(end):
                _bad()
            result.append({**state, "start": start, "end": end,
                           "seats": _int(row.get("seats"), 1, 6)})
        return {"eligible_now": _bool(profile.get("eligible_now")),
                "counts": {k: _int(counts.get(k), 0, 50) for k in
                           ("vehicles_ready", "invitations", "offers", "scheduled")},
                "closed_count": _int(counts.get("closed"), 0, 2**63-1),
                "schedule": result, "schedule_may_be_truncated": len(schedules) >= 50 or len(schedules) > SCHEDULE_LIMIT,
                "as_of": _time(item.get("as_of"))}
