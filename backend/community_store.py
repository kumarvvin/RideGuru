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
from datetime import datetime, timezone
from pathlib import Path
import json
import os
import sqlite3
import threading

from .community_market import CommunityMarket
from .pilot_market import PilotMarket, PILOT_MAPS
from .pilot_tracking import LocationBuffer
from .app import Problem
from . import itineraries

SCHEMA_VERSION = 8
DEMO_SCHEMA_VERSION = 7
MAPS = ("_requests", "_invites", "_offers", "_action_keys", "_released",
        "_original_requests", "_request_keys", "_bid_keys", "_profiles",
        "_availability", "_dispatch_state", "_journeys", "_cases", "_messages", "_share_links", "_share_groups", "_empty_legs", "_pay_settings", "_staff", "_staff_audit", "_businesses", "_customers", "_proposals", "_blocks", "_verifications")
TUPLE_KEYS = {"_action_keys", "_request_keys", "_bid_keys"}

def encode(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False,
                      default=lambda v: sorted(v) if isinstance(v, set) else v.isoformat()
                      if isinstance(v, datetime) else _unsupported(v))

def _unsupported(value):
    raise TypeError(f"Unsupported storage value: {type(value).__name__}")

VERIFY = os.environ.get("RIDEGURU_STORE_VERIFY") == "1"


class _Cache:
    """The live market, what the database holds for it, and the generation it matches."""

    def __init__(self, m, rows, snapshot, generation):
        self.m, self.rows, self.snapshot, self.generation = m, rows, snapshot, generation
        self.next_position = max((row[4] for row in rows.values()), default=-1) + 1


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
        for bucket, key, payload, owner, ride_id, status, position in db.execute(
                "SELECT bucket,entity_key,payload,owner,ride_id,status,position FROM entities ORDER BY bucket,position"):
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

    def _execute(self,path,operation):
        tracking=self.location_buffer.transaction() if self.location_buffer else nullcontext()
        committed=False
        try:
            with self._lock, tracking, self.transaction() as db:
                c=self._current(db)
                m=c.m
                m._audit_query=lambda subjects,db=db:[json.loads(p) for (p,) in db.execute(
                    "SELECT payload FROM audit WHERE json_extract(payload,'$.subject') IN (%s) ORDER BY seq"
                    % ",".join("?"*len(subjects)),list(subjects))] if subjects else []
                try:
                    status,result=operation(m)
                    if self.mode=="pilot" and status<400 and path!="/health":m.reconcile_notices()
                    self._save_changes(db,c)
                finally:
                    m._audit_query=None
                out=self._tail(db,path,status,result)
            committed=True
            return out
        finally:
            if not committed:
                self._cache=None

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
        return self._execute(path,lambda m:m.dispatch(method,path,actor,body))

    def pilot_dispatch(self,method,path,token,body):
        if self.mode!="pilot":raise Problem(403,"Pilot requires separate database")
        return self._execute(path,lambda m:m.pilot_dispatch(method,path,token,body))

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

    def tick(self):
        # Local scheduler only; no impersonated reviewer HTTP identity.
        def run(m):
            if self.mode=="pilot":self.location_buffer.prune(self.clock())
            m._refresh()
            return 200,m.dispatch_cycle()
        return self._execute("/dispatch-cycle",run)
