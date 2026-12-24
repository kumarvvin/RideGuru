# SPDX-License-Identifier: AGPL-3.0-only
"""SQLite-backed synthetic marketplace; not a production multi-tenant datastore.

One writer transaction covers authorization, schedule checks, mutation, audit and
outbox. Atomicity also holds between independent local server processes.

Speed: the market stays in memory between requests. A generation counter in the
database says whether another process (or a direct load/save) changed anything;
only then is everything reloaded. Saving compares each entity with a snapshot of
what is stored and writes only those that changed. Any failure drops the cache,
so the next request starts again from what is committed.
RIDEGURU_STORE_VERIFY=1 also does a full comparison after every save (tests).
"""
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import os
import re
import sqlite3
import threading

from .community_market import CommunityMarket
from .pilot_market import PilotMarket, PILOT_MAPS
from .pilot_tracking import LocationBuffer
from .app import Problem
from . import itineraries
from .app import dt
from .community_recovery import ACTIVE, OPEN
from .ledger import local_day

SCHEMA_VERSION = 8
DEMO_SCHEMA_VERSION = 7
MAPS = ("_requests", "_invites", "_offers", "_action_keys", "_released",
        "_original_requests", "_request_keys", "_bid_keys", "_profiles",
        "_availability", "_dispatch_state", "_journeys", "_cases", "_messages", "_share_links", "_share_groups", "_empty_legs", "_pay_settings", "_staff", "_staff_audit", "_staff_requests", "_case_assignments", "_case_work", "_finance_reviews", "_service_policies", "_guest_bookings", "_businesses", "_customers", "_proposals", "_blocks", "_verifications", "_vehicles", "_travel_profiles", "_saved_places", "_pickup_notes", "_emergency_contacts", "_sos_alerts", "_rider_blocks")
TUPLE_KEYS = {"_action_keys", "_request_keys", "_bid_keys"}

def encode(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False,
                      default=lambda v: sorted(v) if isinstance(v, set) else v.isoformat()
                      if isinstance(v, datetime) else _unsupported(v))

def _unsupported(value):
    raise TypeError(f"Unsupported storage value: {type(value).__name__}")

VERIFY = os.environ.get("RIDEGURU_STORE_VERIFY") == "1"

# Finished rides leave the working set after this long; history reads the archive.
ARCHIVE_AFTER = timedelta(hours=int(os.environ.get("RIDEGURU_ARCHIVE_AFTER_HOURS", "48")))
ARCHIVE_EVERY = timedelta(minutes=10)
# A read may skip the market's maintenance pass (expiry, re-checking invitations, recovery) when
# the last full pass changed nothing and ran less than this long ago. Off (0): a skipped pass can
# leave a rider or driver holding a ride version that the next pass changes (e.g. at pickup time),
# and their next tap is refused as "Ride changed". Reduce read volume instead (one "anything new?"
# check) and keep maintenance cheap (dispatch invites a batch of drivers, not all of them).
QUIET_FOR = timedelta(0)
# Buckets whose entries belong to rides. Anything else that mentions a ride keeps it live.
PER_RIDE = ("_invites", "_offers", "_action_keys", "_released", "_original_requests", "_request_keys",
            "_bid_keys", "_dispatch_state", "_journeys", "_messages", "_share_links", "_proposals",
            "_payments", "_journal", "_refund_requests", "_feedback", "_support_cases", "_flight_plans",
            "_inbox", "_cases", "_pickup_notes", "_sos_alerts")
# Logs that stay live and never keep a ride from archiving: the staff audit log (#137) and finance reviews (#136)
# mention ride ids, but they are read on their own and must not pin every ride a staff member touched.
LIVE_LOGS = ("_staff_audit", "_finance_reviews", "_service_policies")
CLOSED_CASE = ("RESOLVED", "CLOSED", "APPROVED", "REJECTED", "REFUNDED", "DECLINED", "SAFE", "CLOSED_BY_STAFF")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class _Archive:
    """Read-only history of archived rides, for the market's history views (one transaction)."""

    def __init__(self, db):
        self.db = db

    def rides(self, driver=None, passenger=None, status=None, limit=None):
        conds, args = [], []
        for col, val in (("driver", driver), ("passenger", passenger), ("status", status)):
            if val is not None:
                conds.append(f"{col}=?")
                args.append(val)
        sql = "SELECT ride FROM ride_archive" + (" WHERE " + " AND ".join(conds) if conds else "")
        # Oldest first, like the live list (creation order); with a limit, the newest pickups.
        sql += (" ORDER BY pickup_at DESC, ride_id LIMIT %d" % int(limit) if limit
                else " ORDER BY json_extract(ride,'$.created_at'), rowid")
        return [json.loads(p) for (p,) in self.db.execute(sql, args)]

    def completed_between(self, day_from, day_to):
        """#136: completed rides whose Houston completion day is in [day_from, day_to] (archive_days index)."""
        return [json.loads(p) for (p,) in self.db.execute(
            "SELECT ride FROM ride_archive WHERE status='COMPLETED' AND completed_day>=? AND completed_day<=? ORDER BY completed_at, ride_id",
            (day_from, day_to))]

    def entities_for(self, bucket, ride_ids):
        """#136: the stored records of one bucket that belong to these rides' groups, a few hundred ids at a time."""
        ids, out = list(ride_ids), []
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            sql = ("SELECT satellites FROM ride_archive WHERE satellites IS NOT NULL AND group_id IN "
                   "(SELECT group_id FROM ride_archive WHERE ride_id IN (%s)) ORDER BY ride_id" % ",".join("?" * len(chunk)))
            for (rows,) in self.db.execute(sql, chunk):
                out += [(json.loads(key) if b in TUPLE_KEYS else key, decoded(b, payload))
                        for b, key, payload, *_ in json.loads(rows) if b == bucket]
        return out

    def entities(self, bucket, person=None):
        sql, args = "SELECT satellites FROM ride_archive WHERE satellites IS NOT NULL", []
        if person is not None:
            sql += " AND group_id IN (SELECT group_id FROM ride_archive WHERE passenger=? OR driver=?)"
            args = [person, person]
        out = []
        for (rows,) in self.db.execute(sql + " ORDER BY ride_id", args):
            out += [(json.loads(key) if b in TUPLE_KEYS else key, decoded(b, payload))
                    for b, key, payload, *_ in json.loads(rows) if b == bucket]
        return out

    def context(self, ride_ids):
        """Everything stored with these archived rides, by bucket, so their views read as before."""
        ids = list(ride_ids)
        out = {"_requests": {}, "_trip_points": {}}
        if not ids:
            return out
        marks = ",".join("?" * len(ids))
        for rid, ride, sats in self.db.execute(
                f"SELECT ride_id, ride, satellites FROM ride_archive WHERE group_id IN "
                f"(SELECT group_id FROM ride_archive WHERE ride_id IN ({marks}))", ids):
            out["_requests"][rid] = decoded("_requests", ride)
            for b, key, payload, *_ in json.loads(sats or "[]"):
                out.setdefault(b, {})[tuple(json.loads(key)) if b in TUPLE_KEYS else key] = decoded(b, payload)
        for iid, n, rid, a, b in self.db.execute(
                f"SELECT itinerary_id, leg, ride_id, origin_id, destination_id FROM itinerary_legs WHERE ride_id IN "
                f"({','.join('?' * len(out['_requests']))})", list(out["_requests"])):
            out["_trip_points"][rid] = dict(itinerary_id=iid, leg=n, origin_id=a, destination_id=b)
        return out

    def completed_counts(self, since_day):
        return self.db.execute("""SELECT driver, completed_day, count(*) FROM ride_archive
            WHERE status='COMPLETED' AND driver IS NOT NULL AND completed_day>=? GROUP BY driver, completed_day""",
            (since_day,)).fetchall()

    def first_days(self):
        return dict(self.db.execute("""SELECT driver, MIN(completed_day) FROM ride_archive
            WHERE status='COMPLETED' AND driver IS NOT NULL AND completed_day IS NOT NULL GROUP BY driver"""))

    def status_counts(self):
        return dict(self.db.execute("SELECT status, count(*) FROM ride_archive GROUP BY status"))

    def people(self):
        riders = {p: {"rides": n, "completed": c, "cancelled": x} for p, n, c, x in self.db.execute(
            """SELECT passenger, count(*), SUM(status='COMPLETED'), SUM(status IN ('CANCELLED','EXPIRED'))
               FROM ride_archive GROUP BY passenger""")}
        drivers = {d: {"completed": c, "payout_cents": pay or 0, "owed_to_coop_cents": owed or 0} for d, c, pay, owed in self.db.execute(
            """SELECT driver, count(*), SUM(driver_payout_cents), SUM(owed_to_coop_cents) FROM ride_archive
               WHERE status='COMPLETED' AND driver IS NOT NULL GROUP BY driver""")}
        return {"riders": riders, "drivers": drivers}

    # ---- #134: the operations workbench searches history in the database, a page at a time ----
    ARCHIVE_FILTERS = {
        "ids": lambda v: ("ride_id IN (%s)" % ",".join("?" * len(v)), list(v)),
        "id_prefix": lambda v: ("ride_id >= ? AND ride_id < ?", [v, v + "."]),   # an 8-hex booking reference
        "person": lambda v: ("(passenger IN (%s) OR driver IN (%s))" % (",".join("?" * len(v)), ",".join("?" * len(v))), list(v) * 2),
        "status": lambda v: ("status IN (%s)" % ",".join("?" * len(v)), list(v)),
        # Times are stored with the offset they were booked in: compare instants, not text.
        "since": lambda v: ("julianday(pickup_at) >= julianday(?)", [v]),
        "before": lambda v: ("julianday(pickup_at) < julianday(?)", [v]),
        "vehicle": lambda v: ("json_extract(ride,'$.vehicle') = ?", [v]),
        "airport": lambda v: ("json_extract(ride,'$.airport') = ?", [v]),
        "profile": lambda v: ("IFNULL(json_extract(ride,'$.trip_profile.kind'),'PERSONAL') = ?", [v]),
    }

    def _where(self, filters):
        conds, args = [], []
        for name, value in filters.items():
            cond, more = self.ARCHIVE_FILTERS[name](value)
            conds.append(cond)
            args += more
        return (" WHERE " + " AND ".join(conds) if conds else ""), args

    def search(self, filters, newest_first, limit):
        """(total, [(ride_id, pickup_at)] of the first `limit` in pickup order) for these filters."""
        where, args = self._where(filters)
        total = self.db.execute("SELECT count(*) FROM ride_archive" + where, args).fetchone()[0]
        order = " ORDER BY julianday(pickup_at) DESC, ride_id DESC" if newest_first else " ORDER BY julianday(pickup_at), ride_id"
        keys = self.db.execute("SELECT ride_id, pickup_at FROM ride_archive" + where + order + " LIMIT ?", args + [int(limit)]).fetchall()
        return total, [tuple(k) for k in keys]

    def window_counts(self, since, before):
        return dict(self.db.execute("SELECT status, count(*) FROM ride_archive WHERE julianday(pickup_at) >= julianday(?) "
                                    "AND julianday(pickup_at) < julianday(?) GROUP BY status",
                                    (since, before)))

    def people_index(self):
        """Everyone who appears in history: {id: (rides, completed, cancelled, last pickup)} for riders, and driver ids."""
        riders = {p: (n, c or 0, x or 0, last) for p, n, c, x, last in self.db.execute(
            """SELECT passenger, count(*), SUM(status='COMPLETED'), SUM(status IN ('CANCELLED','EXPIRED')), MAX(pickup_at)
               FROM ride_archive GROUP BY passenger""")}
        drivers = {d for (d,) in self.db.execute("SELECT DISTINCT driver FROM ride_archive WHERE driver IS NOT NULL")}
        return riders, drivers

    def money(self):
        q = lambda sql: self.db.execute("SELECT " + sql + " FROM ride_archive WHERE status='COMPLETED'").fetchone()[0] or 0
        return {
            "in_app_paid_cents": q("SUM(CASE WHEN collection='IN_APP' AND collection_status='PAID' THEN total_cents END)"),
            "app_fees_cents": q("SUM(CASE WHEN collection='IN_APP' AND collection_status='PAID' THEN app_fee_cents END)"),
            "unpaid_in_app_rides": q("SUM(CASE WHEN collection='IN_APP' AND IFNULL(collection_status,'')!='PAID' THEN 1 ELSE 0 END)"),
            "direct_collected_cents": q("SUM(CASE WHEN collection='DIRECT' AND collection_status='COLLECTED' THEN total_cents END)"),
            "unconfirmed_direct_rides": q("SUM(CASE WHEN collection='DIRECT' AND IFNULL(collection_status,'')!='COLLECTED' THEN 1 ELSE 0 END)"),
            "owed_to_coop_cents": q("SUM(CASE WHEN collection='DIRECT' THEN owed_to_coop_cents END)"),
        }


class _Cache:
    """The live market, what the database holds for it, and the generation it matches."""

    def __init__(self, m, rows, snapshot, generation):
        self.m, self.rows, self.snapshot, self.generation = m, rows, snapshot, generation
        self.next_position = max((row[4] for row in rows.values()), default=-1) + 1
        self.quiet_since = None


def decoded(bucket, payload):
    value = json.loads(payload)
    if bucket in ("_invites", "_offers"):
        value["expires_at"] = datetime.fromisoformat(value["expires_at"])
    if bucket == "_released":
        value = set(value)
    return value

class SQLiteMarket:
    def __init__(self, path, clock=lambda: datetime.now(timezone.utc), mode="demo", allow_device_gps=False):
        if mode not in ("demo","pilot"):raise ValueError("Invalid local database mode")
        self.mode=mode
        target_version=SCHEMA_VERSION if mode=="pilot" else DEMO_SCHEMA_VERSION
        self.maps=MAPS+(PILOT_MAPS if mode=="pilot" else ())
        self.factory=PilotMarket if mode=="pilot" else CommunityMarket
        self.location_buffer=LocationBuffer(allow_device_gps) if mode=="pilot" else None
        self._cache = None
        self._lock = threading.Lock()
        self._archived_at = None
        self.path = Path(path).resolve()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.clock = clock
        with self.transaction() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone():
                    raise RuntimeError("Refusing to initialize an unrecognized database")
                for statement in (
                    "CREATE TABLE market_meta(mode TEXT PRIMARY KEY CHECK(mode IN ('demo','pilot')))",
                    """CREATE TABLE entities(bucket TEXT NOT NULL, entity_key TEXT NOT NULL,
                       payload TEXT NOT NULL, owner TEXT, ride_id TEXT, status TEXT,
                       position INTEGER NOT NULL, PRIMARY KEY(bucket,entity_key))""",
                    "CREATE INDEX entities_owner ON entities(bucket,owner,status)",
                    "CREATE INDEX entities_ride ON entities(bucket,ride_id,status)",
                    """CREATE TABLE audit(seq INTEGER PRIMARY KEY AUTOINCREMENT,
                       event_id TEXT UNIQUE NOT NULL, payload TEXT NOT NULL)""",
                    """CREATE TABLE outbox(event_id TEXT PRIMARY KEY REFERENCES audit(event_id),
                       kind TEXT NOT NULL, created_at TEXT NOT NULL, delivered_at TEXT)""",
                    """CREATE TABLE local_sink(event_id TEXT PRIMARY KEY REFERENCES outbox(event_id),
                       kind TEXT NOT NULL, delivered_at TEXT NOT NULL)""",
                ):
                    db.execute(statement)
                db.execute("INSERT INTO market_meta VALUES(?)",(self.mode,))
                self.save(db, self.factory(clock), {}, 0)
                db.execute(f"PRAGMA user_version={target_version}")
            elif version in (1,2):
                if self.mode!="demo":raise RuntimeError("Legacy demo data cannot be opened as authenticated pilot")
                db.execute("CREATE TABLE market_meta(mode TEXT PRIMARY KEY CHECK(mode IN ('demo','pilot')))")
                db.execute("INSERT INTO market_meta VALUES('demo')")
                db.execute(f"PRAGMA user_version={target_version}")
            elif version not in ((3,4,5,6,8) if self.mode=="pilot" else (3,7)):
                raise RuntimeError("Unsupported market schema; migration required")
            modes=db.execute("SELECT mode FROM market_meta").fetchall()
            if modes!=[(self.mode,)]:raise RuntimeError("Database mode mismatch; demo and pilot data must be isolated")
            if version != target_version:
                itineraries.migrate(db)
                db.execute(f"PRAGMA user_version={target_version}")
            else:
                itineraries.verify_catalog(db)
            db.execute("""CREATE TABLE IF NOT EXISTS store_generation(
                          id INTEGER PRIMARY KEY CHECK(id=1), n INTEGER NOT NULL)""")
            db.execute("INSERT OR IGNORE INTO store_generation VALUES(1,0)")
            db.execute("CREATE INDEX IF NOT EXISTS audit_subject ON audit(json_extract(payload,'$.subject'))")
            db.execute("""CREATE TABLE IF NOT EXISTS ride_archive(
                ride_id TEXT PRIMARY KEY, group_id TEXT NOT NULL, passenger TEXT NOT NULL, driver TEXT,
                status TEXT NOT NULL, pickup_at TEXT NOT NULL, completed_at TEXT, completed_day TEXT,
                collection TEXT, collection_status TEXT, total_cents INTEGER, app_fee_cents INTEGER,
                owed_to_coop_cents INTEGER, driver_payout_cents INTEGER, archived_at TEXT NOT NULL,
                ride TEXT NOT NULL, satellites TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS archive_passenger ON ride_archive(passenger, pickup_at)")
            db.execute("CREATE INDEX IF NOT EXISTS archive_driver ON ride_archive(driver, status, completed_day)")
            db.execute("CREATE INDEX IF NOT EXISTS archive_group ON ride_archive(group_id)")
            # Totals for the public books and the admin console come from these alone (covering indexes),
            # never from the wide rows that hold each ride's full record.
            db.execute("""CREATE INDEX IF NOT EXISTS archive_money ON ride_archive(status, collection, collection_status,
                          total_cents, app_fee_cents, owed_to_coop_cents)""")
            db.execute("CREATE INDEX IF NOT EXISTS archive_riders ON ride_archive(passenger, status)")
            db.execute("CREATE INDEX IF NOT EXISTS archive_days ON ride_archive(status, completed_day, driver)")
            db.execute("CREATE INDEX IF NOT EXISTS archive_firsts ON ride_archive(status, driver, completed_day)")
            db.execute("""CREATE INDEX IF NOT EXISTS archive_drivers ON ride_archive(driver, status, completed_day,
                          driver_payout_cents, owed_to_coop_cents)""")
        if self.path.is_file():
            self.path.chmod(0o600)

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=10)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA busy_timeout=10000")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def load(self, db, events=True):
        m = self.factory(self.clock)
        if self.mode=="pilot":m.location_buffer=self.location_buffer
        for bucket in self.maps:
            setattr(m, bucket, {})
        old = {}
        archived = db.execute("SELECT 1 FROM sqlite_master WHERE name='ride_archive'").fetchone()
        for bucket, key, payload, owner, ride_id, status, position in db.execute(
                "SELECT bucket,entity_key,payload,owner,ride_id,status,position FROM entities"
                + (" WHERE NOT (bucket='_requests' AND entity_key IN (SELECT ride_id FROM ride_archive))" if archived else "")
                + " ORDER BY bucket,position"):
            if bucket not in self.maps:raise RuntimeError("Unrecognized entity bucket")
            k = tuple(json.loads(key)) if bucket in TUPLE_KEYS else key
            getattr(m, bucket)[k] = decoded(bucket, payload)
            old[(bucket,key)] = (payload,owner,ride_id,status,position)
        itineraries.load(db,m)
        m._events = [json.loads(row[0]) for row in db.execute("SELECT payload FROM audit ORDER BY seq")] if events else []
        return m, old, len(m._events)

    @staticmethod
    def _row(m, bucket, key, value):
        """(payload, owner, ride_id, status) as stored for one entity."""
        owner = ride_id = status = None
        if bucket in ("_requests","_invites","_offers"):
            owner = value.get("passenger") or value.get("driver")
            ride_id = value.get("request") or value.get("id")
            status = value.get("status") or ("ACTIVE" if value["active"] else "CLOSED")
        if bucket in ("_feedback","_support_cases"):
            owner=value.get("author") or value.get("reporter")
            ride_id=value["ride_id"];status=value.get("status")
        if bucket=="_inbox":
            owner=value["recipient"];ride_id=value.get("ride_id");status=value["kind"]
        if bucket=="_flight_plans":
            ride_id=key;owner=m._requests[key]["passenger"]
        if bucket=="_return_watches":
            owner=key;status="ENABLED" if value["enabled"] else "STOPPED"
        return (encode(value),owner,ride_id,status)

    def _full_rows(self, m):
        current = {}
        for bucket in self.maps:
            for index,(key,value) in enumerate(getattr(m,bucket).items()):
                k = encode(key) if bucket in TUPLE_KEYS else key
                current[(bucket,k)] = (*self._row(m,bucket,key,value),index)
        return current

    def save(self, db, m, old, event_count):
        current = self._full_rows(m)
        for bucket,key in old.keys() - current.keys():
            db.execute("DELETE FROM entities WHERE bucket=? AND entity_key=?", (bucket,key))
        for (bucket,key),row in current.items():
            if old.get((bucket,key)) != row:
                db.execute("""INSERT INTO entities(bucket,entity_key,payload,owner,ride_id,status,position)
                    VALUES(?,?,?,?,?,?,?) ON CONFLICT(bucket,entity_key) DO UPDATE SET
                    payload=excluded.payload,owner=excluded.owner,ride_id=excluded.ride_id,
                    status=excluded.status,position=excluded.position""", (bucket,key,*row))
        itineraries.save(db,m)
        self._insert_events(db, m._events[event_count:])
        self._bump(db)

    def _insert_events(self, db, events):
        for event in events:
            db.execute("INSERT INTO audit(event_id,payload) VALUES(?,?)", (event["event_id"],encode(event)))
            db.execute("INSERT INTO outbox(event_id,kind,created_at) VALUES(?,?,?)",
                       (event["event_id"],event["type"],event["at"]))

    def _bump(self, db):
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='store_generation'").fetchone():
            db.execute("UPDATE store_generation SET n=n+1 WHERE id=1")
        self._cache = None

    def _generation(self, db):
        return db.execute("SELECT n FROM store_generation WHERE id=1").fetchone()[0]

    def _current(self, db):
        """The cached market if the database hasn't changed since, otherwise a fresh load."""
        generation = self._generation(db)
        if self._cache is None or self._cache.generation != generation:
            m, rows, _ = self.load(db, events=False)
            snapshot = {bucket: {} for bucket in self.maps}
            for (bucket, key), row in rows.items():
                k = tuple(json.loads(key)) if bucket in TUPLE_KEYS else key
                snapshot[bucket][k] = decoded(bucket, row[0])
            m._persisted_itineraries = set(m._itineraries)
            self._cache = _Cache(m, rows, snapshot, generation)
        return self._cache

    def _save_changes(self, db, c):
        """Write only entities that differ from the snapshot of what is stored."""
        m, wrote = c.m, False
        for bucket in self.maps:
            live, snap = getattr(m, bucket), c.snapshot.setdefault(bucket, {})
            for key, value in live.items():
                if key in snap and snap[key] == value:
                    continue
                k = encode(key) if bucket in TUPLE_KEYS else key
                row = self._row(m, bucket, key, value)
                old = c.rows.get((bucket, k))
                if old is None or old[:4] != row:
                    position = old[4] if old else c.next_position
                    if old is None:
                        c.next_position += 1
                    db.execute("""INSERT INTO entities(bucket,entity_key,payload,owner,ride_id,status,position)
                        VALUES(?,?,?,?,?,?,?) ON CONFLICT(bucket,entity_key) DO UPDATE SET
                        payload=excluded.payload,owner=excluded.owner,ride_id=excluded.ride_id,
                        status=excluded.status,position=excluded.position""", (bucket, k, *row, position))
                    c.rows[(bucket, k)] = (*row, position)
                    wrote = True
                snap[key] = decoded(bucket, row[0])
            for key in [key for key in snap if key not in live]:
                k = encode(key) if bucket in TUPLE_KEYS else key
                db.execute("DELETE FROM entities WHERE bucket=? AND entity_key=?", (bucket, k))
                c.rows.pop((bucket, k), None)
                del snap[key]
                wrote = True
        if m._itineraries.keys() - m._persisted_itineraries:
            itineraries.save(db, m)
            m._persisted_itineraries = set(m._itineraries)
            wrote = True
        if m._events:
            self._insert_events(db, m._events)
            m._events = []
            wrote = True
        if VERIFY:
            full = {key: row[:4] for key, row in self._full_rows(m).items()}
            stored = {key: row[:4] for key, row in c.rows.items()}
            if full != stored:
                missed = sorted(str(k) for k in full.keys() ^ stored.keys() | {k for k in full.keys() & stored.keys() if full[k] != stored[k]})
                raise AssertionError(f"Store snapshot missed changes: {missed[:5]}")
        if wrote:
            db.execute("UPDATE store_generation SET n=n+1 WHERE id=1")
            c.generation += 1

    def drain(self, db):
        """Local mock sink only; no network, customer message or payment."""
        now = self.clock().isoformat()
        rows = db.execute("""SELECT event_id,kind FROM outbox
                          WHERE delivered_at IS NULL ORDER BY rowid LIMIT 100""").fetchall()
        for event_id,kind in rows:
            db.execute("INSERT OR IGNORE INTO local_sink VALUES(?,?,?)",(event_id,kind,now))
            db.execute("UPDATE outbox SET delivered_at=? WHERE event_id=?",(now,event_id))
        return len(rows)

    def _execute(self,path,operation,read=False):
        tracking=self.location_buffer.transaction() if self.location_buffer else nullcontext()
        committed=False
        try:
            with self._lock, tracking, self.transaction() as db:
                c=self._current(db)
                m=c.m
                self._restore_for_path(db,c,path)
                m._archive=_Archive(db)
                now=self.clock()
                m._maintenance_due=not (read and c.quiet_since is not None and timedelta(0)<=now-c.quiet_since<QUIET_FOR)
                m._read_phase=read
                m._audit_query=lambda subjects,db=db:[json.loads(p) for (p,) in db.execute(
                    "SELECT payload FROM audit WHERE json_extract(payload,'$.subject') IN (%s) ORDER BY seq"
                    % ",".join("?"*len(subjects)),list(subjects))] if subjects else []
                try:
                    status,result=operation(m)
                    if self.mode=="pilot" and status<400 and path!="/health":m.reconcile_notices()
                    generation=c.generation
                    self._save_changes(db,c)
                    if c.generation!=generation:c.quiet_since=None
                    elif m._maintenance_due:c.quiet_since=now
                finally:
                    m._audit_query=None
                    m._archive=None
                    m._maintenance_due=True
                    m._read_phase=False
                    m._drop_indexes()
                out=self._tail(db,path,status,result)
            committed=True
            return out
        finally:
            if not committed:
                self._cache=None

    # ---------- archive: finished rides leave the working set ----------
    def archive_now(self):
        """Move rides finished more than ARCHIVE_AFTER ago (and their entries) to ride_archive."""
        with self._lock, self.transaction() as db:
            c = self._current(db)
            try:
                moved = self._archive(db, c)
            except BaseException:
                self._cache = None
                raise
        return moved

    def _archive(self, db, c):
        m, now = c.m, self.clock()
        cutoff = now - ARCHIVE_AFTER
        def finished(r):
            if r["status"] in OPEN | ACTIVE:
                return False
            if r["status"] == "COMPLETED" and (r.get("locked_pricing") or {}).get("collection") == "IN_APP" \
                    and r.get("collection_status") != "PAID":
                return False   # unpaid: stays on the admin's attention list
            last = max(dt(r["pickup_at"]), dt(r["completed_at"]) if r.get("completed_at") else dt(r["pickup_at"]))
            return last < cutoff
        rides = set(m._requests)
        candidates = {rid for rid, r in m._requests.items() if finished(r)}
        if not candidates:
            return 0
        # Rides that share an itinerary or an entry are archived together, or not at all.
        parent = {rid: rid for rid in candidates}
        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        blocked = set()
        def join(ids):
            ids = list(ids)
            if any(i not in candidates for i in ids):
                blocked.update(i for i in ids if i in candidates)
                return
            for other in ids[1:]:
                parent[find(other)] = find(ids[0])
        for row in m._itineraries.values():
            join(r for r in row["rides"] if r)
        owner = {}   # (bucket, key) -> rides it mentions
        unattached = []
        for (bucket, key), row in c.rows.items():
            if bucket == "_requests" or bucket in LIVE_LOGS:
                continue
            refs = set(UUID_RE.findall(key + row[0])) & rides
            if bucket not in PER_RIDE:
                blocked |= refs & candidates   # shared data still points at the ride: keep it live
                continue
            if refs and bucket in ("_cases", "_support_cases", "_refund_requests", "_sos_alerts") and \
                    decoded(bucket, row[0]).get("status") not in CLOSED_CASE:
                blocked |= refs & candidates   # open case or refund: keep the ride live
            if refs:
                owner[(bucket, key)] = refs
                join(refs)
            else:
                unattached.append((bucket, key))
        # Second pass: entries that only point at other entries of a ride (a bid key -> its offer).
        by_entry = {}
        for (bucket, key), refs in owner.items():
            for i in UUID_RE.findall(key):
                by_entry[i] = refs
        for bucket, key in unattached:
            refs = set()
            for i in UUID_RE.findall(key + c.rows[(bucket, key)][0]):
                refs |= by_entry.get(i, set())
            if refs:
                owner[(bucket, key)] = refs
        # A blocked ride blocks its whole group.
        groups = {}
        for rid in candidates:
            groups.setdefault(find(rid), set()).add(rid)
        bad = {find(rid) for rid in blocked}
        for (bucket, key), refs in owner.items():
            if refs - candidates:
                bad |= {find(r) for r in refs & candidates}
        moving = {g: ids for g, ids in groups.items() if g not in bad}
        if not moving:
            return 0
        leader_of = {rid: g for g, ids in moving.items() for rid in ids}
        satellites = {g: [] for g in moving}
        for (bucket, key), refs in owner.items():
            g = leader_of.get(next(iter(refs)))
            if g is not None:
                satellites[g].append((bucket, key))
        stamp = now.isoformat()
        for g, ids in moving.items():
            sat_rows = [[bucket, key, *c.rows[(bucket, key)][:4]] for bucket, key in sorted(satellites[g])]
            for rid in sorted(ids):
                r = m._requests[rid]
                price = r.get("locked_pricing") or {}
                db.execute("""INSERT INTO ride_archive VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                    rid, g, r["passenger"], r.get("driver"), r["status"], r["pickup_at"], r.get("completed_at"),
                    local_day(r["completed_at"]).isoformat() if r.get("completed_at") else None,
                    price.get("collection"), r.get("collection_status"), price.get("total_cents"),
                    price.get("app_fee_cents", 0), price.get("owed_to_coop_cents", 0),
                    price.get("driver_payout_cents", 0), stamp,
                    c.rows[("_requests", rid)][0], json.dumps(sat_rows) if rid == g else None))
                # The ride's own row stays in entities (round-trip legs point at it); loading skips it.
                c.rows.pop(("_requests", rid), None)
                c.snapshot["_requests"].pop(rid, None)
                m._requests.pop(rid, None)
                m._trip_points.pop(rid, None)
            for bucket, key in satellites[g]:
                self._drop(db, c, bucket, key, json.loads(key) if bucket in TUPLE_KEYS else key)
        db.execute("UPDATE store_generation SET n=n+1 WHERE id=1")
        c.generation += 1
        return sum(len(ids) for ids in moving.values())

    def _drop(self, db, c, bucket, key, k):
        db.execute("DELETE FROM entities WHERE bucket=? AND entity_key=?", (bucket, key))
        c.rows.pop((bucket, key), None)
        c.snapshot[bucket].pop(tuple(k) if isinstance(k, list) else k, None)
        getattr(c.m, bucket).pop(tuple(k) if isinstance(k, list) else k, None)

    def _restore_for_path(self, db, c, path):
        """Opening an archived ride by its ID brings it (and its group) back into the working set."""
        for rid in UUID_RE.findall(path):
            if rid in c.m._requests:
                continue
            row = db.execute("SELECT group_id FROM ride_archive WHERE ride_id=?", (rid,)).fetchone()
            if row:
                self._restore(db, c, row[0])

    def _restore(self, db, c, group):
        m = c.m
        rows = db.execute("SELECT ride_id, ride, satellites FROM ride_archive WHERE group_id=?", (group,)).fetchall()
        entries = [("_requests", rid, ride, *self._row(m, "_requests", rid, decoded("_requests", ride))[1:]) for rid, ride, _ in rows]
        for _, _, sats in rows:
            entries += [tuple(x) for x in json.loads(sats or "[]")]
        for bucket, key, payload, owner, ride_id, status in entries:
            k = tuple(json.loads(key)) if bucket in TUPLE_KEYS else key
            position = c.next_position
            c.next_position += 1
            db.execute("""INSERT INTO entities(bucket,entity_key,payload,owner,ride_id,status,position) VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(bucket,entity_key) DO UPDATE SET payload=excluded.payload,owner=excluded.owner,
                ride_id=excluded.ride_id,status=excluded.status,position=excluded.position""",
                       (bucket, key, payload, owner, ride_id, status, position))
            c.rows[(bucket, key)] = (payload, owner, ride_id, status, position)
            getattr(m, bucket)[k] = decoded(bucket, payload)
            c.snapshot[bucket][k] = decoded(bucket, payload)
        for iid, n, rid, a, b in db.execute(
                "SELECT itinerary_id, leg, ride_id, origin_id, destination_id FROM itinerary_legs WHERE ride_id IN (%s)"
                % ",".join("?" * len(rows)), [r[0] for r in rows]):
            m._trip_points[rid] = dict(itinerary_id=iid, leg=n, origin_id=a, destination_id=b)
        db.execute("DELETE FROM ride_archive WHERE group_id=?", (group,))
        db.execute("UPDATE store_generation SET n=n+1 WHERE id=1")
        c.generation += 1

    def _tail(self,db,path,status,result):
        if path=="/health":result["persistence"]="sqlite"
        if status<400 and path in ("/ops-status","/dispatch-cycle"):
            if path=="/dispatch-cycle":result["local_deliveries"]=self.drain(db)
            result["outbox_pending"]=db.execute("SELECT count(*) FROM outbox WHERE delivered_at IS NULL").fetchone()[0]
            result["outbox_delivered"]=db.execute("SELECT count(*) FROM local_sink").fetchone()[0]
            result["audit_events"]=db.execute("SELECT count(*) FROM audit").fetchone()[0]
            result["persistence"]="sqlite"
        return status,result

    def dispatch(self, method, path, actor, body):
        if self.mode!="demo":raise Problem(403,"Pilot requires authenticated sessions")
        return self._execute(path,lambda m:m.dispatch(method,path,actor,body),read=method=="GET")

    def pilot_dispatch(self,method,path,token,body):
        if self.mode!="pilot":raise Problem(403,"Pilot requires separate database")
        return self._execute(path,lambda m:m.pilot_dispatch(method,path,token,body),read=method=="GET")

    def pilot_route_plan(self,token,body,matrix_cache):
        if self.mode!="pilot":raise Problem(403,"Pilot requires separate database")
        # First authenticate and validate using existing planner before requesting
        # fixed centre routing data. Revalidate identity, inventory and schedule
        # in a fresh transaction after network I/O. Never persist the matrix.
        self.pilot_dispatch("POST","/return-plan",token,body)
        matrix=matrix_cache.get()
        def run(m):
            actor,_=m.session(token)
            if actor["role"]!="driver":raise Problem(404,"Endpoint unavailable")
            m._refresh()
            return 200,m.return_plan(actor["id"],body,matrix=matrix)
        return self._execute("/return-plan",run)

    def bootstrap_reviewer(self,name,password):
        if self.mode!="pilot":raise Problem(403,"Pilot database required")
        return self._execute("/bootstrap",lambda m:(201,m.create_account(name,password,"reviewer")))[1]

    def staff_recovery(self,request_id,reason):
        """Local operator only (#137): approve an elevated team request when no second admin exists."""
        if self.mode!="pilot":raise Problem(403,"Pilot database required")
        return self._execute("/staff-recovery",lambda m:(200,m.local_recovery_approve(request_id,reason)))[1]

    def tick(self):
        # Local scheduler only; no impersonated reviewer HTTP identity.
        def run(m):
            if self.mode=="pilot":self.location_buffer.prune(self.clock())
            m._refresh()
            return 200,m.dispatch_cycle()
        out=self._execute("/dispatch-cycle",run)
        now=self.clock()
        if self._archived_at is None or now-self._archived_at>=ARCHIVE_EVERY:
            self._archived_at=now
            self.archive_now()
        return out
