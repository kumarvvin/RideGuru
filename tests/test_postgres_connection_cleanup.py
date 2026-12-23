# SPDX-License-Identifier: AGPL-3.0-only
"""Dedicated PostgreSQL connection ownership and failure regression tests."""
from contextlib import nullcontext
import os
import unittest
from uuid import uuid4

from backend.postgres_reservations import PostgresReservations


DSN = os.environ.get("RIDEGURU_TEST_PG_DSN")
REQUIRED = os.environ.get("RIDEGURU_REQUIRE_PG_TESTS") == "1"


class ConnectionDouble:
    """Fault injection only: no claim of database behavior from this double."""
    def __init__(self, *, commit_error=None, rollback_error=None, close_error=None,
                 autocommit=False):
        self.closed = False
        self.autocommit = autocommit
        self.commit_error = commit_error
        self.rollback_error = rollback_error
        self.close_error = close_error
        self.calls = []

    def cursor(self):
        return nullcontext(self)

    def execute(self, statement):
        pass

    def commit(self):
        self.calls.append("commit")
        if self.commit_error:
            raise self.commit_error

    def rollback(self):
        self.calls.append("rollback")
        if self.rollback_error:
            raise self.rollback_error

    def close(self):
        self.calls.append("close")
        if self.close_error:
            raise self.close_error
        self.closed = True

    # Model psycopg's ordinary context-manager behavior for pre-fix regression.
    def __enter__(self):
        return self

    def __exit__(self, typ, value, tb):
        if self.closed:
            return
        if typ:
            try:
                self.rollback()
            except Exception:
                pass
        else:
            self.commit()
        self.close()


class ConnectionCleanupFaultTests(unittest.TestCase):
    def db(self, conn):
        return PostgresReservations(lambda: conn, "rg_test_cleanup")

    def test_commit_failure_preserved_despite_cleanup_failure(self):
        original = RuntimeError("commit failed")
        conn = ConnectionDouble(commit_error=original,
                                rollback_error=RuntimeError("rollback failed"),
                                close_error=RuntimeError("close failed"))
        with self.assertRaises(RuntimeError) as caught:
            with self.db(conn).transaction():
                pass
        self.assertIs(caught.exception, original)
        self.assertEqual(conn.calls, ["commit", "rollback", "close"])

    def test_body_failure_preserved_despite_cleanup_failure(self):
        original = ValueError("body failed")
        conn = ConnectionDouble(rollback_error=RuntimeError("rollback failed"),
                                close_error=RuntimeError("close failed"))
        with self.assertRaises(ValueError) as caught:
            with self.db(conn).transaction():
                raise original
        self.assertIs(caught.exception, original)
        self.assertEqual(conn.calls, ["rollback", "close"])

    def test_success_closes_and_invalid_autocommit_never_executes(self):
        conn = ConnectionDouble()
        with self.db(conn).transaction():
            pass
        self.assertTrue(conn.closed)
        self.assertEqual(conn.calls, ["commit", "close"])

        conn = ConnectionDouble(autocommit=True)
        with self.assertRaisesRegex(RuntimeError, "Transactions required"):
            with self.db(conn).transaction():
                self.fail("autocommit must fail before yielding")
        self.assertTrue(conn.closed)
        self.assertEqual(conn.calls, ["close"])

    def test_close_failure_after_commit_is_not_reported_as_success(self):
        original = RuntimeError("close failed")
        conn = ConnectionDouble(close_error=original)
        with self.assertRaises(RuntimeError) as caught:
            with self.db(conn).transaction():
                pass
        self.assertIs(caught.exception, original)
        self.assertEqual(conn.calls, ["commit", "close"])

    def test_disconnected_connection_preserves_error(self):
        conn = ConnectionDouble()
        original = RuntimeError("connection lost")
        with self.assertRaises(RuntimeError) as caught:
            with self.db(conn).transaction():
                conn.close()
                raise original
        self.assertIs(caught.exception, original)
        self.assertEqual(conn.calls, ["close"])


@unittest.skipUnless(DSN or REQUIRED, "Isolated PostgreSQL DSN not configured")
class PostgresConnectionCleanupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not DSN:
            raise RuntimeError("PostgreSQL CI required but DSN missing")
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        d = conninfo_to_dict(DSN)
        if (d.get("dbname") != "rideguru_test"
                or d.get("host") not in ("127.0.0.1", "localhost")
                or any(k in d for k in ("hostaddr", "service", "options"))):
            raise RuntimeError("Tests must use isolated local rideguru_test database")
        cls.psycopg = psycopg

    def connect(self, *, autocommit=False):
        conn = self.psycopg.connect(DSN, autocommit=autocommit, connect_timeout=5)
        self.addCleanup(conn.close)
        return conn

    def test_deferred_fk_commit_failure_closes_connection_and_rolls_back(self):
        schema = "rg_test_" + uuid4().hex
        def drop_schema():
            with self.connect(autocommit=True) as conn:
                conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        self.addCleanup(drop_schema)
        with self.connect(autocommit=True) as setup:
            setup.execute(f'CREATE SCHEMA "{schema}"')
            setup.execute(f'CREATE TABLE "{schema}".parent(id int PRIMARY KEY)')
            setup.execute(f'CREATE TABLE "{schema}".child(id int REFERENCES "{schema}".parent(id) '
                          'DEFERRABLE INITIALLY DEFERRED)')
        conn = self.connect()
        db = PostgresReservations(lambda: conn, schema)
        with self.assertRaises(self.psycopg.errors.ForeignKeyViolation) as caught:
            with db.transaction() as cur:
                cur.execute("INSERT INTO child VALUES (1)")
                self.assertEqual(cur.execute("SELECT count(*) FROM child").fetchone()[0], 1)
        self.assertEqual(caught.exception.sqlstate, "23503")
        self.assertTrue(conn.closed, "failed commit leaked dedicated connection")
        with self.connect() as check:
            self.assertEqual(check.execute(f'SELECT count(*) FROM "{schema}".child').fetchone()[0], 0)

    def test_success_and_rollback_close_real_connections(self):
        schema = "rg_test_" + uuid4().hex
        conn = self.connect()
        db = PostgresReservations(lambda: conn, schema)
        with db.transaction(setup=True) as cur:
            self.assertEqual(cur.execute("SELECT 1").fetchone()[0], 1)
        self.assertTrue(conn.closed)
        conn = self.connect()
        db = PostgresReservations(lambda: conn, schema)
        original = ValueError("intentional rollback")
        with self.assertRaises(ValueError) as caught:
            with db.transaction(setup=True) as cur:
                cur.execute("SELECT 1")
                raise original
        self.assertIs(caught.exception, original)
        self.assertTrue(conn.closed)

    def test_invalid_autocommit_connection_closed(self):
        conn = self.connect(autocommit=True)
        db = PostgresReservations(lambda: conn, "rg_test_cleanup")
        with self.assertRaisesRegex(RuntimeError, "Transactions required"):
            with db.transaction(setup=True):
                self.fail("autocommit must fail before yielding")
        self.assertTrue(conn.closed)
