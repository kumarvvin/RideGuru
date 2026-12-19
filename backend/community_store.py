# SPDX-License-Identifier: AGPL-3.0-only
"""SQLite-backed synthetic marketplace; not a production multi-tenant datastore.

One writer transaction covers authorization, schedule checks, mutation, audit and
outbox. Atomicity also holds between independent local server processes.
"""
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
import json
import sqlite3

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

    def load(self, db):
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
        m._events = [json.loads(row[0]) for row in db.execute("SELECT payload FROM audit ORDER BY seq")]
        return m, old, len(m._events)

    def save(self, db, m, old, event_count):
        current = {}
        for bucket in self.maps:
            for index,(key,value) in enumerate(getattr(m,bucket).items()):
                k = encode(key) if bucket in TUPLE_KEYS else key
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
                current[(bucket,k)] = (encode(value),owner,ride_id,status,index)
        for bucket,key in old.keys() - current.keys():
            db.execute("DELETE FROM entities WHERE bucket=? AND entity_key=?", (bucket,key))
        for (bucket,key),row in current.items():
            if old.get((bucket,key)) != row:
                db.execute("""INSERT INTO entities(bucket,entity_key,payload,owner,ride_id,status,position)
                    VALUES(?,?,?,?,?,?,?) ON CONFLICT(bucket,entity_key) DO UPDATE SET
                    payload=excluded.payload,owner=excluded.owner,ride_id=excluded.ride_id,
                    status=excluded.status,position=excluded.position""", (bucket,key,*row))
        itineraries.save(db,m)
        for event in m._events[event_count:]:
            db.execute("INSERT INTO audit(event_id,payload) VALUES(?,?)", (event["event_id"],encode(event)))
            db.execute("INSERT INTO outbox(event_id,kind,created_at) VALUES(?,?,?)",
                       (event["event_id"],event["type"],event["at"]))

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
        with tracking, self.transaction() as db:
            m,old,count=self.load(db)
            status,result=operation(m)
            if self.mode=="pilot" and status<400 and path!="/health":m.reconcile_notices()
            self.save(db,m,old,count)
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
