# SPDX-License-Identifier: AGPL-3.0-only
"""Back up, restore and drill the protected PostgreSQL test schema (#250). Synthetic data only.

  backup   --dsn-env VAR --schema S --out DIR       pg_dump (custom format) of one schema + manifest
  restore  --dsn-env VAR --dump FILE --manifest M   checks the dump, restores into an EMPTY target
                                                    database, then compares the ledger digests
  digest   --dsn-env VAR --schema S                 prints the ledger digests (before/after a deploy)

The connection string is read from the environment variable named by --dsn-env, never from the
command line, and never printed. Uses pg_dump, pg_restore and psql (16 or newer) from PATH. Nothing else is contacted.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

# The tables a restore must reproduce exactly: rides, holds, completion, the test payment ledger,
# ratings/tips and the migration record. Missing tables (older schema) are reported as absent.
LEDGER = ("schema_migration", "pilot_principal", "ride", "reservation", "offer", "trip_completion",
          "test_payment_authorization", "capture_journal", "trip_tip", "trip_rating", "ride_place")
_SCHEMA = re.compile(r"rg_test_[a-z0-9_]{1,40}")
_NEWER_SETTING = re.compile(r"SET transaction_timeout = 0;$")


def _dsn(var):
    value = os.environ.get(var or "")
    if not value:
        raise SystemExit(f"set {var} in the environment")
    return value


def _schema(value):
    if not _SCHEMA.fullmatch(value or ""):
        raise SystemExit("schema must be a synthetic rg_test_* schema")
    return value


def _pg(tool, dsn, *args, stdin=None):
    """Run pg_dump/pg_restore with the password in the child's environment only: never on a command line
    (visible to other processes) and never in an error message."""
    from psycopg.conninfo import conninfo_to_dict
    c = conninfo_to_dict(dsn)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env["PGPASSWORD"] = c.get("password") or ""
    conn = [f"--host={c.get('host', '127.0.0.1')}", f"--port={c.get('port', '5432')}",
            f"--username={c['user']}", f"--dbname={c['dbname']}", "--no-password"]
    r = subprocess.run([tool, *conn, *args], env=env, input=stdin, capture_output=True, text=True)
    if r.returncode != 0:
        detail = (r.stderr or "").replace(env["PGPASSWORD"], "***") if env["PGPASSWORD"] else (r.stderr or "")
        raise SystemExit(f"{tool} failed: " + detail.strip()[-600:])
    return r.stdout


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def digests(dsn, schema):
    import psycopg
    out = {}
    with psycopg.connect(dsn, autocommit=True) as conn:
        for table in LEDGER:
            exists = conn.execute("SELECT to_regclass(%s)", (f'"{schema}"."{table}"',)).fetchone()[0]
            if exists is None:
                out[table] = None
                continue
            row = conn.execute(f"""SELECT count(*), md5(coalesce(string_agg(x::text, '|' ORDER BY x::text), ''))
                                   FROM "{schema}"."{table}" x""").fetchone()
            out[table] = {"rows": row[0], "md5": row[1]}
    return out


def backup(dsn, schema, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dump = out / f"rideguru-{schema}-{stamp}.dump"
    _pg("pg_dump", dsn, "--format=custom", "--no-owner", "--no-privileges", f"--schema={schema}", f"--file={dump}")
    manifest = {"kind": "rideguru-pg-backup", "schema": schema, "taken_at": stamp,
                "dump": dump.name, "sha256": sha256_file(dump), "bytes": dump.stat().st_size,
                "ledger": digests(dsn, schema)}
    path = out / (dump.stem + ".manifest.json")
    path.write_text(json.dumps(manifest, indent=2) + "\n")
    return dump, path, manifest


def restore(dsn, dump, manifest_path):
    m = json.loads(Path(manifest_path).read_text())
    if m.get("kind") != "rideguru-pg-backup" or sha256_file(dump) != m["sha256"]:
        raise SystemExit("refused: dump does not match its manifest")
    import psycopg
    with psycopg.connect(dsn, autocommit=True) as conn:
        if conn.execute("SELECT to_regnamespace(%s)", (m["schema"],)).fetchone()[0] is not None:
            raise SystemExit("refused: the target already has this schema; restore only into an empty target")
        # Migration 001 creates btree_gist in public; a single-schema dump does not carry extensions.
        conn.execute("CREATE EXTENSION IF NOT EXISTS btree_gist WITH SCHEMA public")
    # pg_restore to SQL, then psql in one transaction that stops at the first error. A newer client
    # than the server writes settings the server does not know (pg_restore 17 sets transaction_timeout
    # on PostgreSQL 16); only those session settings are dropped, nothing else.
    sql = subprocess.run(["pg_restore", "--no-owner", "--no-privileges", "--file=-", str(dump)],
                         capture_output=True, text=True, check=True).stdout
    sql = "\n".join(line for line in sql.split("\n") if not _NEWER_SETTING.match(line))
    _pg("psql", dsn, "--quiet", "--set=ON_ERROR_STOP=1", "--single-transaction", "--file=-", stdin=sql)
    after = digests(dsn, m["schema"])
    if after != m["ledger"]:
        changed = sorted(t for t in m["ledger"] if after.get(t) != m["ledger"][t])
        raise SystemExit("restore differs from backup in: " + ", ".join(changed))
    return after


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup"); b.add_argument("--dsn-env", required=True); b.add_argument("--schema", required=True)
    b.add_argument("--out", required=True)
    r = sub.add_parser("restore"); r.add_argument("--dsn-env", required=True); r.add_argument("--dump", required=True)
    r.add_argument("--manifest", required=True)
    d = sub.add_parser("digest"); d.add_argument("--dsn-env", required=True); d.add_argument("--schema", required=True)
    a = p.parse_args(argv)
    if a.cmd == "backup":
        dump, path, m = backup(_dsn(a.dsn_env), _schema(a.schema), a.out)
        print(json.dumps({"dump": str(dump), "manifest": str(path), "sha256": m["sha256"],
                          "rides": (m["ledger"].get("ride") or {}).get("rows")}))
    elif a.cmd == "restore":
        after = restore(_dsn(a.dsn_env), a.dump, a.manifest)
        print(json.dumps({"restored": True, "identical_tables": sorted(t for t, v in after.items() if v is not None)}))
    else:
        print(json.dumps(digests(_dsn(a.dsn_env), _schema(a.schema)), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
