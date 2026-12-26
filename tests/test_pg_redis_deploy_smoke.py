# SPDX-License-Identifier: AGPL-3.0-only
"""#250 the protected test-deployment smoke script passes against a real local runtime (PostgreSQL 16,
Redis 7, the SYNTHETIC fixture map) and fails when the runtime is unhealthy."""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import map_fixture
from backend.houston_map import dataset as map_dataset
from e2e_pg_admin_console import StaffConsoleBrowser

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("rg_smoke", ROOT / "deploy" / "railway-protected" / "smoke.py")
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


class DeploySmokeTests(StaffConsoleBrowser):
    def fixture_map(self):
        tmp = tempfile.mkdtemp(prefix="rg-map-")
        self.addCleanup(shutil.rmtree, tmp, True)
        manifest = map_fixture.dataset(tmp)
        env = patch.dict(os.environ, {"RIDEGURU_MAP_DATA_DIR": os.path.join(tmp, "data")})
        env.start()
        self.addCleanup(env.stop)
        map_dataset._current.update(folder=None, dataset=None, error=None)
        self.addCleanup(map_dataset._current.update, folder=None, dataset=None, error=None)
        return manifest

    def test_smoke_passes_on_a_healthy_runtime_and_fails_on_an_unhealthy_one(self):
        manifest = self.fixture_map()
        runtime, host, port, pw = self.runtime()
        base = "http://127.0.0.1:%d" % port
        def run(*args):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):          # keep the CI report's last line unittest's own
                code = smoke.main(["--base", base, "--host", host, *args])
            return code, out.getvalue()

        with patch.dict(os.environ, {"RIDEGURU_SMOKE_RIDER_PASSWORD": pw["rider_one"]}):
            code, out = run("--expect-dataset", manifest["dataset_id"])
            self.assertEqual(code, 0, out)
            self.assertIn("SMOKE OK", out)
            self.assertNotIn("FAIL", out)
            self.assertIn("PASS map dataset is the published one", out)
            self.assertNotIn(pw["rider_one"], out)
            code, out = run("--expect-dataset", "0" * 32)
            self.assertEqual(code, 1)
            self.assertIn("FAIL map dataset is the published one", out)
        with patch.object(runtime, "ready", return_value=False):
            code, out = run()
            self.assertEqual(code, 1)
            self.assertIn("FAIL health", out)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([DeploySmokeTests("test_smoke_passes_on_a_healthy_runtime_and_fails_on_an_unhealthy_one")])


if __name__ == "__main__":
    unittest.main()
