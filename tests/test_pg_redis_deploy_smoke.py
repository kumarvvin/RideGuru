# SPDX-License-Identifier: AGPL-3.0-only
"""#250 the protected test-deployment smoke script passes against a real local runtime (PostgreSQL 16,
Redis 7, the SYNTHETIC fixture map) and fails when the runtime is unhealthy."""
import importlib.util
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
        with patch.dict(os.environ, {"RIDEGURU_SMOKE_RIDER_PASSWORD": pw["rider_one"]}):
            self.assertEqual(smoke.main(["--base", base, "--host", host,
                                         "--expect-dataset", manifest["dataset_id"]]), 0)
            self.assertEqual(smoke.main(["--base", base, "--host", host, "--expect-dataset", "0" * 32]), 1)
        with patch.object(runtime, "ready", return_value=False):
            self.assertEqual(smoke.main(["--base", base, "--host", host]), 1)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([DeploySmokeTests("test_smoke_passes_on_a_healthy_runtime_and_fails_on_an_unhealthy_one")])


if __name__ == "__main__":
    unittest.main()
