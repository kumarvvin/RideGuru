# SPDX-License-Identifier: AGPL-3.0-only
"""#250 map data package: reproducible archive, verified install, nothing swapped in on failure.

Uses the SYNTHETIC fixture dataset (tests/map_fixture.py) built by the real pipeline.
"""
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile
import unittest

import gzip

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import houston_map_package as pkg  # noqa: E402


class MapPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # A small synthetic dataset folder (standard library only, so this runs in the basic test job):
        # the package tool checks files and the dataset id, not the map content.
        cls.tmp = tempfile.mkdtemp(prefix="rg-pkg-")
        cls.data = os.path.join(cls.tmp, "data")
        os.makedirs(os.path.join(cls.data, "tiles", "10"))
        with open(os.path.join(cls.data, "graph.bin"), "wb") as f:
            f.write(bytes(range(256)) * 64)
        with open(os.path.join(cls.data, "places.tsv.gz"), "wb") as raw:
            with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as f:
                f.write("Synthetic Test Place\t29.75\t-95.36\n".encode())
        with open(os.path.join(cls.data, "tiles", "10", "240-421.mvt"), "wb") as f:
            f.write(b"synthetic tile")
        meta = {"format": pkg.FORMAT, "dataset_id": pkg.dataset_id(cls.data),
                "source": {"name": "SYNTHETIC TEST FIXTURE (not real streets)", "file": "synthetic.osm.pbf",
                           "sha256": "0" * 64, "osm_timestamp": None},
                "built_at": "2026-12-26T00:00:00Z", "bbox": [29.2, -96.1, 30.3, -94.7]}
        with open(os.path.join(cls.data, "manifest.json"), "w") as f:
            json.dump(meta, f)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="rg-pkg-work-"))
        self.addCleanup(shutil.rmtree, self.work, True)

    def packed(self, name="houston"):
        return pkg.pack(self.data, self.work / name)

    def test_pack_is_reproducible_and_complete(self):
        a1, m1, man1 = self.packed("one")
        a2, m2, man2 = self.packed("two")
        self.assertEqual(a1.read_bytes(), a2.read_bytes())
        self.assertEqual(man1["archive"]["sha256"], man2["archive"]["sha256"])
        self.assertEqual(man1["dataset_id"], json.loads((Path(self.data) / "manifest.json").read_text())["dataset_id"])
        self.assertEqual(man1["license"], "ODbL-1.0")
        self.assertIn("OpenStreetMap contributors", man1["attribution"])
        self.assertEqual(set(man1["files"]), set(pkg._files(self.data)))
        for key in ("sha256", "osm_timestamp", "file"):
            self.assertIn(key, man1["source"])

    def test_install_verifies_then_swaps_and_keeps_previous(self):
        archive, manifest, m = self.packed()
        dest = self.work / "volume" / "houston-map"
        pkg.install(archive, manifest, dest, expect_sha256=m["archive"]["sha256"])
        self.assertEqual(pkg.dataset_id(dest), m["dataset_id"])
        pkg.install(archive, manifest, dest)
        self.assertTrue((dest.parent / "houston-map.previous").is_dir())
        self.assertEqual(sorted(p.name for p in dest.parent.iterdir()), ["houston-map", "houston-map.previous"])

    def refused(self, fn):
        with self.assertRaises(pkg.PackageError):
            fn()

    def test_every_mismatch_is_refused_and_the_installed_copy_stays(self):
        archive, manifest, m = self.packed()
        dest = self.work / "houston-map"
        pkg.install(archive, manifest, dest)
        before = pkg.dataset_id(dest)
        # Wrong published checksum.
        self.refused(lambda: pkg.install(archive, manifest, dest, expect_sha256="0" * 64))
        # A changed archive.
        bad = self.work / "bad.tar.gz"
        data = bytearray(archive.read_bytes()); data[len(data) // 2] ^= 1
        bad.write_bytes(bytes(data))
        self.refused(lambda: pkg.install(bad, manifest, dest))
        # A manifest that names a different file hash (and an archive that matches the manifest's own sha).
        forged = json.loads(manifest.read_text())
        first = sorted(forged["files"])[0]
        forged["files"][first]["sha256"] = "f" * 64
        fm = self.work / "forged.manifest.json"; fm.write_text(json.dumps(forged))
        self.refused(lambda: pkg.install(archive, fm, dest))
        # A missing file and an unsafe path, each in an archive whose sha the manifest claims.
        for case in ("missing", "unsafe"):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as tar:
                for rel in sorted(m["files"])[1 if case == "missing" else 0:]:
                    tar.add(Path(self.data) / rel, arcname="houston-map/" + rel)
                if case == "unsafe":
                    info = tarfile.TarInfo("houston-map/../escape.txt"); info.size = 1
                    tar.addfile(info, io.BytesIO(b"x"))
            evil = self.work / f"{case}.tar.gz"; evil.write_bytes(buf.getvalue())
            claim = json.loads(manifest.read_text()); claim["archive"]["sha256"] = pkg.sha256_file(evil)
            cm = self.work / f"{case}.manifest.json"; cm.write_text(json.dumps(claim))
            self.refused(lambda: pkg.install(evil, cm, dest))
        self.assertFalse((self.work / "escape.txt").exists())
        self.assertEqual(pkg.dataset_id(dest), before)
        self.assertEqual([p.name for p in self.work.iterdir() if p.name.startswith(".houston-map-")], [])

    def test_a_dataset_that_does_not_match_its_manifest_is_not_packed(self):
        copy = self.work / "copy"
        shutil.copytree(self.data, copy)
        with open(copy / "places.tsv.gz", "ab") as f:
            f.write(b"\0")
        self.refused(lambda: pkg.pack(copy, self.work / "x"))


if __name__ == "__main__":
    unittest.main()
