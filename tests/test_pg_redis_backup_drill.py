# SPDX-License-Identifier: AGPL-3.0-only
"""#250 backup and restore drill on real PostgreSQL 16: a schema with real completed, tipped and rated
journeys is dumped, restored into a fresh empty database, and every ledger table matches exactly.
A tampered dump and a restore over an existing schema are refused."""
import importlib.util
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import uuid

try:
    import psycopg
except ImportError:  # the basic test job has no PostgreSQL client; the parent class skips there
    psycopg = None

import test_pg_redis_ratings_tips as rt
import test_pg_redis_dispatch as dispatch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("rg_backup", ROOT / "deploy" / "railway-protected" / "backup.py")
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)


class BackupDrillTests(rt.RatingsTipsTests):
    def test_backup_restores_an_identical_ledger(self):
        ride = self.completed(fare=7600)
        self.tip(ride, "PERCENT_15", 0)
        self.rate(ride, 5, ["ON_TIME"])
        self.completed(fare=6100)
        out = tempfile.mkdtemp(prefix="rg-backup-")
        self.addCleanup(shutil.rmtree, out, True)
        drill = "rideguru_drill_" + uuid.uuid4().hex[:12]
        with psycopg.connect(dispatch.DSN, autocommit=True) as c:
            c.execute(f'CREATE DATABASE "{drill}"')

        def drop():
            with psycopg.connect(dispatch.DSN, autocommit=True) as c:
                c.execute(f'DROP DATABASE IF EXISTS "{drill}" WITH (FORCE)')
        self.addCleanup(drop)
        target = dispatch.DSN.rsplit("/", 1)[0] + "/" + drill
        dump, manifest, m = backup.backup(dispatch.DSN, self.schema, out)
        self.assertEqual(m["ledger"]["ride"]["rows"], 2)
        self.assertEqual(m["ledger"]["trip_tip"]["rows"], 1)
        # Refused: over the live schema, and a tampered dump.
        with self.assertRaises(SystemExit):
            backup.restore(dispatch.DSN, dump, manifest)
        bad = Path(out) / "bad.dump"
        data = bytearray(dump.read_bytes()); data[-10] ^= 1; bad.write_bytes(bytes(data))
        with self.assertRaises(SystemExit):
            backup.restore(target, bad, manifest)
        try:
            after = backup.restore(target, dump, manifest)
        except SystemExit as exc:
            self.assertNotIn(target.split("@")[0].rsplit(":", 1)[-1], str(exc))     # never the password
            raise AssertionError(str(exc)) from None
        self.assertEqual(after, m["ledger"])
        self.assertEqual(after, backup.digests(dispatch.DSN, self.schema))      # source unchanged


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([BackupDrillTests("test_backup_restores_an_identical_ledger")])


if __name__ == "__main__":
    unittest.main()
