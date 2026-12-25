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
from backend.postgres_staff_access import PostgresStaffAccess
from backend.postgres_support_compliance import PostgresSupportCompliance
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


@unittest.skipUnless(DSN or REQUIRED, "Isolated PostgreSQL DSN not configured")
class VehicleGarageReviewTests(VehicleGarageTests):
    """#234 renewal and independent staff review on real PostgreSQL."""
    # Run only the review tests here, not the inherited submission tests a second time.
    test_normalized_receipt_owner_access_and_revocation = None
    test_input_and_concurrent_duplicate_plate = None
    test_pending_registration_cannot_be_assigned = None

    def setUp(self):
        super().setUp()
        staff = PostgresStaffAccess(self.connect, self.schema)
        for name, role in (("lead_one", "LEAD"), ("auditor_one", "AUDITOR"), ("membership_one", "MEMBERSHIP")):
            staff.provision_test_member(name, PASSWORD, role)
        self.lead = staff.login("lead_one", PASSWORD)["token"]
        self.auditor = staff.login("auditor_one", PASSWORD)["token"]
        self.membership = staff.login("membership_one", PASSWORD)["token"]

    def review(self, token, kind, subject, decision="APPROVED", version=1, key=None, reason="Synthetic evidence checked"):
        return self.garage.review(token, key or uuid4(), kind, subject, version, decision, reason)

    def rows(self, sql, args=()):
        with self.db.transaction() as cur:
            cur.execute(sql, args)
            return cur.fetchall()

    def test_add_review_and_garage_state(self):
        reg = self.submit()["registration_id"]
        g = self.garage.garage(self.tokens["driver_one"])
        self.assertEqual([(r["registration_id"], r["status"]) for r in g["registrations"]], [(reg, "PENDING_REVIEW")])
        self.assertEqual(len(g["vehicles"]), 1)                       # pending is not a vehicle
        self.assertFalse(g["vehicles"][0]["details_available"])       # seeded vehicle: no garage details
        queue = self.garage.review_queue(self.lead)["items"]
        self.assertEqual([(i["kind"], i["subject_id"], i["plate"]) for i in queue], [("REGISTRATION", reg, "TEST101")])
        # Unauthorized reviewers: a driver, a passenger and an auditor without drivers.verify.
        for token in (self.tokens["driver_one"], self.tokens["rider_one"]):
            with self.assertRaises(ReservationError):
                self.review(token, "REGISTRATION", reg)
        self.assert_error("FORBIDDEN", self.review, self.auditor, "REGISTRATION", reg)
        self.assert_error("FORBIDDEN", self.garage.review_queue, self.auditor)
        self.assert_error("STALE_EVIDENCE", self.review, self.lead, "REGISTRATION", reg, version=2)
        key = uuid4()
        approved = self.review(self.lead, "REGISTRATION", reg, key=key)
        self.assertEqual(approved, self.review(self.lead, "REGISTRATION", reg, key=key))   # same-key retry
        self.assert_error("IDEMPOTENCY_MISMATCH", self.review, self.lead, "REGISTRATION", reg, "REJECTED", key=key)
        self.assert_error("ALREADY_DECIDED", self.review, self.membership, "REGISTRATION", reg, "REJECTED")
        self.assertEqual(self.rows("SELECT count(*) FROM fixture_vehicle_review"), [(1,)])
        self.assertEqual(self.rows("SELECT count(*) FROM staff_audit WHERE action='staff.vehicle_review'"), [(1,)])
        g = PostgresVehicleGarage(self.connect, self.schema).garage(self.tokens["driver_one"])   # restart
        new = next(v for v in g["vehicles"] if v["vehicle_id"] == approved["vehicle_id"])
        self.assertEqual((new["make"], new["model"], new["plate"], new["seats"], new["dispatchable"]),
                         ("HONDA", "Civic", "TEST101", 4, True))
        self.assertEqual(g["registrations"][0]["status"], "APPROVED")
        self.assertEqual(self.garage.garage(self.tokens["driver_two"])["vehicles"], [])   # no foreign data
        self.assertEqual(self.garage.review_queue(self.lead)["items"], [])

    def test_rejected_registration_creates_no_vehicle(self):
        reg = self.submit()["registration_id"]
        self.review(self.membership, "REGISTRATION", reg, "REJECTED", reason="Plate photo unreadable")
        g = self.garage.garage(self.tokens["driver_one"])
        self.assertEqual((g["registrations"][0]["status"], g["registrations"][0]["decision_reason"]),
                         ("REJECTED", "Plate photo unreadable"))
        self.assertEqual(self.rows("SELECT count(*) FROM synthetic_vehicle"), [(1,)])

    def test_renewal_expired_rejected_stale_and_hold(self):
        driver = self.tokens["driver_one"]
        vehicle = str(self.verified_vehicle)
        with self.db.transaction() as cur:             # an expired vehicle
            cur.execute("UPDATE synthetic_vehicle SET verified_until=clock_timestamp()-interval '1 day' WHERE id=%s",
                        (vehicle,))
        before = self.rows("SELECT verified_until FROM synthetic_vehicle WHERE id=%s", (vehicle,))[0][0]
        g = self.garage.garage(driver)["vehicles"][0]
        self.assertEqual((g["verification_expired"], g["dispatchable"], g["can_renew"]), (True, False, True))
        self.assert_error("NOT_FOUND", self.garage.request_renewal, self.tokens["driver_two"], uuid4(), vehicle)
        key = uuid4()
        first = self.garage.request_renewal(driver, key, vehicle)
        self.assertEqual(first, self.garage.request_renewal(driver, key, vehicle))
        self.assert_error("RENEWAL_PENDING", self.garage.request_renewal, driver, uuid4(), vehicle)
        # Pending evidence changes nothing.
        self.assertEqual(self.rows("SELECT verified_until FROM synthetic_vehicle WHERE id=%s", (vehicle,))[0][0], before)
        self.review(self.lead, "RENEWAL", first["renewal_id"], "REJECTED", reason="Inspection overdue")
        g = self.garage.garage(driver)["vehicles"][0]
        self.assertEqual((g["renewal"]["status"], g["verification_expired"], g["can_renew"]), ("REJECTED", True, True))
        second = self.garage.request_renewal(driver, uuid4(), vehicle)
        self.assertEqual(second["evidence_version"], 2)
        self.assert_error("ALREADY_DECIDED", self.review, self.lead, "RENEWAL", first["renewal_id"])
        self.assert_error("STALE_EVIDENCE", self.review, self.lead, "RENEWAL", second["renewal_id"], version=1)
        # A compliance hold is separate from verification: approval renews but doesn't lift the hold.
        PostgresSupportCompliance(self.connect, self.schema).place_hold(self.lead, uuid4(), self.driver,
                                                                        "VEHICLE_INSPECTION", vehicle=vehicle)
        approved = self.review(self.lead, "RENEWAL", second["renewal_id"], version=2)
        g = self.garage.garage(driver)["vehicles"][0]
        self.assertEqual((g["verification_expired"], g["on_hold"], g["dispatchable"], g["renewal"]["status"]),
                         (False, True, False, "APPROVED"))
        self.assertGreater(datetime.fromisoformat(approved["verified_until"]), datetime.now(timezone.utc) + timedelta(days=360))

    def test_booked_snapshot_and_label_survive_renewal(self):
        reg = self.submit(plate="TEST301")["registration_id"]
        vehicle = self.review(self.lead, "REGISTRATION", reg)["vehicle_id"]
        rider, driver = self.tokens["rider_one"], self.tokens["driver_one"]
        rides = []
        for car in (vehicle, str(self.verified_vehicle)):
            ride = self.accounts.request(rider, uuid4(), self.start + timedelta(hours=3 * len(rides)),
                                         self.end + timedelta(hours=3 * len(rides)), 2)["ride_id"]
            with self.db.transaction() as cur:
                cur.execute("""INSERT INTO invitation(ride_id, ride_version, driver_id, expires_at)
                               VALUES (%s,1,%s,clock_timestamp()+interval '10 minutes')""", (ride, self.driver))
            offer = self.accounts.offer(driver, uuid4(), ride, 1, 7500)["offer_id"]
            held = self.accounts.reserve(rider, uuid4(), ride, 1, offer)
            self.accounts.assign(driver, uuid4(), ride, held["version"], car)
            rides.append(ride)
        snap = self.rows("""SELECT a.vehicle_verified_until, l.plate FROM synthetic_assignment_snapshot a
                            LEFT JOIN fixture_assignment_vehicle_label l ON l.reservation_id=a.reservation_id
                            JOIN reservation h ON h.id=a.reservation_id WHERE h.ride_id=%s""", (rides[0],))
        self.assertEqual(snap[0][1], "TEST301")
        renewal = self.garage.request_renewal(driver, uuid4(), vehicle)
        self.review(self.lead, "RENEWAL", renewal["renewal_id"])
        after = self.rows("""SELECT a.vehicle_verified_until, l.plate FROM synthetic_assignment_snapshot a
                             LEFT JOIN fixture_assignment_vehicle_label l ON l.reservation_id=a.reservation_id
                             JOIN reservation h ON h.id=a.reservation_id WHERE h.ride_id=%s""", (rides[0],))
        self.assertEqual(after, snap)                                # booked history is not rewritten
        legacy = self.rows("""SELECT l.plate FROM synthetic_assignment_snapshot a
                              LEFT JOIN fixture_assignment_vehicle_label l ON l.reservation_id=a.reservation_id
                              JOIN reservation h ON h.id=a.reservation_id WHERE h.ride_id=%s""", (rides[1],))
        self.assertEqual(legacy, [(None,)])                          # pre-garage vehicle: label unavailable
        with self.assertRaises(self.check_violation), self.db.transaction() as cur:
            cur.execute("UPDATE fixture_assignment_vehicle_label SET plate='TEST999'")

    def test_concurrent_reviews_decide_once(self):
        reg = self.submit(plate="TEST401")["registration_id"]
        barrier = Barrier(2, timeout=10)

        def run(token):
            barrier.wait()
            try:
                return self.review(token, "REGISTRATION", reg)["decision"]
            except ReservationError as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = sorted(pool.map(run, (self.lead, self.membership)))
        self.assertEqual(results, ["ALREADY_DECIDED", "APPROVED"])
        self.assertEqual(self.rows("SELECT count(*) FROM synthetic_vehicle"), [(2,)])
