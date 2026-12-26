# SPDX-License-Identifier: AGPL-3.0-only
"""Package, verify and install the built Houston map dataset outside git (#250).

The dataset (about 60 MB) is built from an OpenStreetMap extract by scripts/build_houston_map.py and is
never committed. This tool makes one reproducible archive of it plus a manifest, and installs that
archive into a persistent folder (for example a Railway volume) only after every check passes.

  pack     --data DIR --out NAME            -> NAME.tar.gz and NAME.manifest.json (byte-for-byte reproducible)
  verify   --archive A --manifest M         -> checks the archive against its manifest
  install  --archive A --manifest M --dest D [--expect-sha256 HEX]
                                            -> verify, unpack beside D, re-check every file and the
                                               dataset id, then swap in atomically (old copy kept as
                                               D.previous). Any failure leaves D untouched.

Standard library only. Nothing is downloaded: fetch the archive yourself (from wherever the owner
keeps it) and pass --expect-sha256 with the value published for it.
"""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tarfile
import tempfile

FORMAT = 1
ATTRIBUTION = "© OpenStreetMap contributors"
LICENSE = ("Map data © OpenStreetMap contributors, available under the Open Database License (ODbL) 1.0: "
           "https://opendatacommons.org/licenses/odbl/1-0/ . This archive is a Derivative Database of "
           "OpenStreetMap and is offered under the ODbL 1.0. Credit OpenStreetMap wherever the map is shown "
           "(the RideGuru map shows the attribution on screen).")
MAX_FILES = 64
MAX_BYTES = 512 * 1024 * 1024


class PackageError(Exception):
    pass


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def dataset_id(folder):
    """The builder's content id: every file but manifest.json, by sorted relative path."""
    digest = hashlib.sha256()
    for file in sorted(Path(folder).rglob("*")):
        rel = file.relative_to(folder).as_posix()
        if file.is_file() and rel != "manifest.json":
            digest.update(rel.encode())
            digest.update(sha256_file(file).encode())
    return digest.hexdigest()[:32]


def _files(folder):
    folder = Path(folder)
    out = []
    for file in sorted(folder.rglob("*")):
        if file.is_symlink():
            raise PackageError(f"symbolic link not allowed: {file}")
        if file.is_file():
            out.append(file.relative_to(folder).as_posix())
    return out


def _builder_commit():
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True,
                              cwd=Path(__file__).resolve().parent).stdout.strip() or None
    except Exception:
        return None


def pack(data, out):
    data = Path(data)
    meta = json.loads((data / "manifest.json").read_text())
    if meta.get("format") != FORMAT or dataset_id(data) != meta.get("dataset_id"):
        raise PackageError("dataset folder does not match its manifest (dataset_id)")
    files = _files(data)
    tar_bytes = io.BytesIO()
    # Reproducible: fixed order, owner, mode and time; gzip header without name or time.
    with tarfile.open(fileobj=tar_bytes, mode="w", format=tarfile.PAX_FORMAT) as tar:
        dirs = sorted({str(PurePosixPath(f).parent) for f in files if "/" in f})
        for d in dirs:
            info = tarfile.TarInfo("houston-map/" + d)
            info.type, info.mode, info.mtime, info.uid, info.gid, info.uname, info.gname = (
                tarfile.DIRTYPE, 0o755, 0, 0, 0, "", "")
            tar.addfile(info)
        for f in files:
            info = tarfile.TarInfo("houston-map/" + f)
            info.size, info.mode, info.mtime, info.uid, info.gid, info.uname, info.gname = (
                (data / f).stat().st_size, 0o644, 0, 0, 0, "", "")
            with open(data / f, "rb") as fh:
                tar.addfile(info, fh)
    archive = Path(str(out) + ".tar.gz")
    with open(archive, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as gz:
        gz.write(tar_bytes.getvalue())
    manifest = {
        "format": FORMAT, "kind": "rideguru-houston-map-package",
        "dataset_id": meta["dataset_id"], "built_at": meta.get("built_at"), "bbox": meta.get("bbox"),
        "counts": meta.get("counts"), "source": meta["source"], "builder_commit": _builder_commit(),
        "license": "ODbL-1.0", "attribution": ATTRIBUTION, "license_notice": LICENSE,
        "archive": {"file": archive.name, "sha256": sha256_file(archive), "bytes": archive.stat().st_size},
        "files": {f: {"sha256": sha256_file(data / f), "bytes": (data / f).stat().st_size} for f in files},
    }
    manifest_path = Path(str(out) + ".manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    return archive, manifest_path, manifest


def _load_manifest(path):
    m = json.loads(Path(path).read_text())
    if m.get("kind") != "rideguru-houston-map-package" or m.get("format") != FORMAT:
        raise PackageError("not a RideGuru map package manifest")
    if not isinstance(m.get("files"), dict) or not 1 <= len(m["files"]) <= MAX_FILES:
        raise PackageError("manifest file list invalid")
    return m


def verify(archive, manifest, expect_sha256=None):
    m = _load_manifest(manifest)
    got = sha256_file(archive)
    if expect_sha256 and got != expect_sha256.lower():
        raise PackageError("archive sha256 differs from the published value")
    if got != m["archive"]["sha256"]:
        raise PackageError("archive sha256 differs from its manifest")
    return m


def _safe_extract(archive, dest, expected):
    total = 0
    with tarfile.open(archive, "r:gz") as tar:
        seen = set()
        for member in tar:
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts or not name.parts or name.parts[0] != "houston-map":
                raise PackageError(f"unsafe path in archive: {member.name}")
            rel = PurePosixPath(*name.parts[1:]).as_posix() if len(name.parts) > 1 else ""
            if member.isdir():
                continue
            if not member.isfile() or rel not in expected or rel in seen:
                raise PackageError(f"unexpected entry in archive: {member.name}")
            total += member.size
            if total > MAX_BYTES:
                raise PackageError("archive larger than allowed")
            seen.add(rel)
            target = Path(dest) / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(member) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
        if seen != set(expected):
            raise PackageError("archive is missing files: " + ", ".join(sorted(set(expected) - seen)))


def install(archive, manifest, dest, expect_sha256=None):
    m = verify(archive, manifest, expect_sha256)
    dest = Path(dest).resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".houston-map-", dir=dest.parent))
    try:
        _safe_extract(archive, stage, m["files"])
        for rel, want in m["files"].items():
            if sha256_file(stage / rel) != want["sha256"]:
                raise PackageError(f"file differs from manifest: {rel}")
        inner = json.loads((stage / "manifest.json").read_text())
        if inner.get("dataset_id") != m["dataset_id"] or dataset_id(stage) != m["dataset_id"]:
            raise PackageError("dataset id does not match")
        previous = dest.with_name(dest.name + ".previous")
        if dest.exists():
            if previous.exists():
                shutil.rmtree(previous)
            dest.rename(previous)
        stage.rename(dest)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return m


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pack"); p.add_argument("--data", required=True); p.add_argument("--out", required=True)
    v = sub.add_parser("verify"); v.add_argument("--archive", required=True); v.add_argument("--manifest", required=True)
    v.add_argument("--expect-sha256")
    i = sub.add_parser("install"); i.add_argument("--archive", required=True); i.add_argument("--manifest", required=True)
    i.add_argument("--dest", required=True); i.add_argument("--expect-sha256")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "pack":
            archive, manifest, m = pack(args.data, args.out)
            print(json.dumps({"archive": str(archive), "sha256": m["archive"]["sha256"], "bytes": m["archive"]["bytes"],
                              "manifest": str(manifest), "dataset_id": m["dataset_id"]}))
        elif args.cmd == "verify":
            m = verify(args.archive, args.manifest, args.expect_sha256)
            print(json.dumps({"verified": True, "dataset_id": m["dataset_id"]}))
        else:
            m = install(args.archive, args.manifest, args.dest, args.expect_sha256)
            print(json.dumps({"installed": args.dest, "dataset_id": m["dataset_id"]}))
    except (PackageError, OSError, ValueError, KeyError, tarfile.TarError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
