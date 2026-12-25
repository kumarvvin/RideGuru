# SPDX-License-Identifier: AGPL-3.0-only
"""Real PostgreSQL coverage for vehicle submissions and the assignment boundary."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from threading import Barrier
import unittest
from uuid import uuid4

from backend.postgres_pilot_lifecycle import PostgresPilotLifecycle
from backend.postgres_reservations import PostgresReservations, ReservationError
from backend.postgres_vehicle_garage import PostgresVehicleGarage


DSN = os.environ.get("RIDEGURU_TEST_PG_DSN")
REQUIRED = os.environ.get("RIDEGURU_REQUIRE_PG_TESTS") == "1"
PASSWORD = "synthetic-garage-test-passphrase"


@unittest.skipUnless(DSN or REQUIRED, "Isolated PostgreSQL DSN not configured")
class VehicleGarageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not DSN:
            raise RuntimeError("PostgreSQL CI required but DSN missing")
        import psycopg
        from psycopg.conninfo import conninfo_to_dict

        values = conninfo_to_dict(DSN)
        if (values.get("dbname") != "rideguru_test"
                or values.get("host") not in ("127.0.0.1", "localhost")
                or values.keys() & {"hostaddr", "service", "options"}):
            raise RuntimeError("Tests require the isolated loopback rideguru_test database")
        cls.connect = staticmethod(lambda: psycopg.connect(DSN, connect_timeout=5))
        cls.check_violation = psycopg.errors.CheckViolation

    def setUp(self):
        self.schema = "rg_test_" + uuid4().hex
        self.db = PostgresReservations(self.connect, self.schema)
        self.addCleanup(self.drop_schema)
        self.db.migrate()
        self.garage = PostgresVehicleGarage(self.connect, self.schema)
        self.accounts = PostgresPilotLifecycle(self.connect, self.schema)
        self.driver, other, rider, self.verified_vehicle = (uuid4() for _ in range(4))
        now = datetime.now(timezone.utc)
        self.start = now + timedelta(hours=2)
        self.end = now + timedelta(hours=3)
        verified_until = now + timedelta(days=7)
        with self.db.transaction() as cur:
            cur.execute("INSERT INTO rider(id) VALUES (%s)", (rider,))
            cur.executemany("""INSERT INTO driver
                               (id, eligible, verified_until, available_from, available_until, seat_capacity)
                               VALUES (%s,true,%s,%s,%s,4)""",
                            [(d, verified_until, now - timedelta(hours=1), verified_until)
                             for d in (self.driver, other)])
            cur.execute("""INSERT INTO synthetic_vehicle(id, driver_id, seat_capacity, ready, verified_until)
                           VALUES (%s,%s,4,true,%s)""", (self.verified_vehicle, self.driver, verified_until))
        self.tokens = {}
        for name, role, actor in (("driver_one", "driver", self.driver),
                                  ("driver_two", "driver", other), ("rider_one", "passenger", rider)):
            self.accounts.provision_test_account(name, PASSWORD, role, actor)
            self.tokens[name] = self.accounts.login(name, PASSWORD)["token"]

    def drop_schema(self):
        with self.db.transaction(setup=True) as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE')

    def submit(self, name="driver_one", *, key=None, **changes):
        fields = {"make": " Honda ", "model": " Civic ", "plate": "test101", "seats": 4, **changes}
        return self.garage.submit_registration(self.tokens[name], key or uuid4(), **fields)

    def assert_error(self, code, method, *args, **kwargs):
        with self.assertRaises(ReservationError) as raised:
            method(*args, **kwargs)
        self.assertEqual(raised.exception.code, code)

    def test_normalized_receipt_owner_access_and_revocation(self):
        key = uuid4()
        first = self.submit(key=key)
        self.assertEqual(first, self.submit(key=key, make="HONDA", plate="TEST101"))
        self.assert_error("IDEMPOTENCY_MISMATCH", self.submit, key=key, seats=5)
        self.assert_error("FORBIDDEN", self.submit, "rider_one", plate="TEST102")
        self.assert_error("FORBIDDEN", self.garage.list_registrations, self.tokens["rider_one"])
        self.assertEqual(self.garage.list_registrations(self.tokens["driver_two"])["registrations"], [])
        self.submit(plate="TEST102")
        restored = PostgresVehicleGarage(self.connect, self.schema)
        token = self.tokens["driver_one"]
        listed = restored.list_registrations(token)
        self.assertEqual([r["plate"] for r in listed["registrations"]], ["TEST102", "TEST101"])
        record = listed["registrations"][1]
        self.assertEqual((record["registration_id"], record["make"], record["model"], record["status"]),
                         (first["registration_id"], "HONDA", "Civic", "PENDING_REVIEW"))
        self.assertTrue(restored.list_registrations(token, limit=1)["truncated"])
        self.accounts.login("driver_one", PASSWORD)
        self.assert_error("UNAUTHENTICATED", restored.list_registrations, token)
        self.assert_error("UNAUTHENTICATED", self.submit, key=key)
        with self.assertRaises(self.check_violation), self.db.transaction() as cur:
            cur.execute("UPDATE fixture_vehicle_registration SET model='Changed' WHERE id=%s",
                        (first["registration_id"],))

    def test_input_and_concurrent_duplicate_plate(self):
        self.assert_error("INVALID_FIXTURE_PLATE", self.submit, plate="ABC123")
        self.assert_error("INVALID_VEHICLE_DETAILS", self.submit, model="<script>")
        self.assert_error("INVALID_NUMBER", self.submit, seats=True)

        def race(requests):
            barrier = Barrier(2, timeout=10)

            def run(request):
                name, key, plate = request
                barrier.wait()
                try:
                    return self.submit(name, key=key, plate=plate)["registration_id"]
                except ReservationError as error:
                    return error.code

            with ThreadPoolExecutor(max_workers=2) as pool:
                return list(pool.map(run, requests))

        request = ("driver_one", uuid4(), "TEST201")
        first, second = race([request, request])
        self.assertEqual(first, second)
        self.assertEqual(first, self.submit(key=request[1], plate="TEST201")["registration_id"])
        results = race([("driver_one", uuid4(), "TEST202"), ("driver_two", uuid4(), "test202")])
        self.assertEqual(results.count("FIXTURE_PLATE_IN_USE"), 1)
        with self.db.transaction() as cur:
            cur.execute("SELECT count(*) FROM fixture_vehicle_registration")
            self.assertEqual(cur.fetchone(), (2,))

    def test_pending_registration_cannot_be_assigned(self):
        registration = self.submit()["registration_id"]
        rider, driver = self.tokens["rider_one"], self.tokens["driver_one"]
        ride = self.accounts.request(rider, uuid4(), self.start, self.end, 2)["ride_id"]
        with self.db.transaction() as cur:
            cur.execute("""INSERT INTO invitation(ride_id, ride_version, driver_id, expires_at)
                           VALUES (%s,1,%s,clock_timestamp()+interval '10 minutes')""", (ride, self.driver))
        offer = self.accounts.offer(driver, uuid4(), ride, 1, 7500)["offer_id"]
        held = self.accounts.reserve(rider, uuid4(), ride, 1, offer)
        self.assert_error("VEHICLE_INELIGIBLE", self.accounts.assign,
                          driver, uuid4(), ride, held["version"], registration)
        assigned = self.accounts.assign(driver, uuid4(), ride, held["version"], self.verified_vehicle)
        self.assertEqual(assigned["vehicle_id"], str(self.verified_vehicle))
        with self.db.transaction() as cur:
            cur.execute("SELECT count(*) FROM synthetic_vehicle")
            self.assertEqual(cur.fetchone(), (1,))
