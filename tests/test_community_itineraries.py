# SPDX-License-Identifier: AGPL-3.0-only
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier

from backend.app import Problem
from backend.community_market import CommunityMarket, DEMO_ACTORS
from backend.community_store import SQLiteMarket
from backend.itineraries import PLACES


class ItineraryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"rides.db"
        self.now=datetime(2026,12,17,18,tzinfo=timezone.utc)
        self.clock=lambda:self.now
        self.store=SQLiteMarket(self.path,self.clock)
        self.command=dict(request_id="round-0001",origin_id="v1-katy-1",destination_id="v1-iah-0",
                          pickup_at=self.at(2),return_at=self.at(5),vehicle="SEDAN",seats=2,bags=1)

    def at(self,hours):
        return (self.now+timedelta(hours=hours)).isoformat()

    def submit(self,store=None,actor="rider-a",**changes):
        return (store or self.store).dispatch("POST","/itineraries",DEMO_ACTORS[actor],
                                             {**self.command,**changes})

    def query(self,path="/requests",actor="rider-a"):
        return self.store.dispatch("GET",path,DEMO_ACTORS[actor],{})[1]

    def counts(self):
        with sqlite3.connect(self.path) as db:
            return [db.execute("SELECT count(*) FROM "+table).fetchone()[0]
                    for table in ("itineraries","itinerary_legs","audit","outbox","entities")]

    def test_concurrent_replay_and_restart(self):
        stores=[SQLiteMarket(self.path,self.clock) for _ in range(8)]
        gate=Barrier(len(stores))
        def attempt(store):
            gate.wait(timeout=10)
            return self.submit(store)
        with ThreadPoolExecutor(len(stores)) as pool:
            results=list(pool.map(attempt,stores))
        self.assertEqual(sorted(code for code,_ in results),[200]*7+[201])
        self.assertTrue(all(r==results[0][1] for _,r in results))
        self.assertEqual(self.counts()[:4],[1,2,3,3])
        self.assertEqual(self.submit(SQLiteMarket(self.path,self.clock)),(200,results[0][1]))
        with self.assertRaises(Problem) as e:self.submit(return_at=self.at(6))
        self.assertEqual(e.exception.status,409)
        self.assertEqual(len(self.query()),2)
        self.assertEqual(self.submit(actor="rider-b")[0],201)
        self.assertEqual(len(self.query(actor="rider-b")),2)

    def test_second_leg_failure_rolls_back_everything(self):
        before=self.counts()
        with sqlite3.connect(self.path) as db:
            db.execute("""CREATE TRIGGER fail_leg BEFORE INSERT ON itinerary_legs WHEN NEW.leg=2
                          BEGIN SELECT RAISE(ABORT,'test injected failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):self.submit()
        self.assertEqual(before,self.counts())
        self.assertEqual(self.query(),[])
        self.assertEqual(self.query("/invitations","driver-a"),[])
        with sqlite3.connect(self.path) as db:db.execute("DROP TRIGGER fail_leg")
        self.assertEqual(self.submit()[0],201)

    def test_invalid_leg_never_publishes(self):
        for store in (self.store,CommunityMarket(self.clock)):
            for changes in (dict(return_at=self.at(2.25)),dict(return_at=self.at(800)),
                            dict(origin_id="bad"),dict(origin_id=[]),dict(destination_id="v1-katy-0"),
                            dict(destination_id="v1-hou-0",origin_id="v1-clear-lake-0"),
                            dict(address="untrusted"),dict(distance_miles10=10),dict(airport="IAH")):
                with self.assertRaises(Problem):self.submit(store,**changes)
            self.assertEqual(store.dispatch("GET","/requests",DEMO_ACTORS["rider-a"],{})[1],[])
            self.assertEqual(store.dispatch("GET","/invitations",DEMO_ACTORS["driver-a"],{})[1],[])

    def test_reversed_points_and_scoping(self):
        _,trip=self.submit(destination_id="v1-downtown-1")
        a,b=self.query()
        self.assertEqual([a["id"],b["id"]],trip["ride_ids"])
        self.assertEqual(a["trip_points"]["destination_id"],b["trip_points"]["origin_id"])
        self.assertEqual(b["trip_points"]["destination_id"],"v1-katy-1")
        self.assertEqual(self.query(actor="rider-b"),[])
        for path,role in [("/invitations","driver-a"),("/recovery-desk","reviewer")]:
            rows=self.query(path,role)
            self.assertTrue(rows)
            self.assertNotIn("trip_points",json.dumps(rows))
        with self.assertRaises(Problem):self.submit(actor="driver-a")

    def test_pickup_change_overlap_rejected(self):
        self.submit()
        a,b=self.query()
        for ride,hour in [(a,4.5),(b,2.5)]:
            with self.assertRaises(Problem) as error:
                self.store.dispatch("POST","/requests/"+ride["id"]+"/pickup",DEMO_ACTORS["rider-a"],
                                    dict(request_id="change-001",expected_version=1,
                                         observed_at=self.at(0),ready_at=self.at(hour)))
            self.assertEqual(error.exception.status,409)
        self.assertEqual([r["pickup_at"] for r in self.query()],[self.at(2),self.at(5)])

    def test_catalog_and_schema(self):
        html=(Path(__file__).resolve().parents[1]/"web/community.html").read_text(encoding="utf8")
        self.assertEqual(json.loads(html.split("const placesById=")[1].split(";",1)[0]),PLACES)
        self.submit(return_at=None)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(),[])
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE itinerary_legs SET origin_id='bad'")
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")

    def test_prior_sqlite_versions_keep_existing_data(self):
        for mode,prior,target in (("demo",3,7),("pilot",6,8)):
            path=self.path.with_name(mode+".db")
            store=SQLiteMarket(path,self.clock,mode)
            if mode=="demo":
                _,old=store.dispatch("POST","/requests",DEMO_ACTORS["rider-a"],
                    dict(request_id="legacy-001",airport="HOU",zone="Downtown",
                         direction="FROM_AIRPORT",pickup_at=self.at(3),vehicle="SEDAN",seats=2,bags=1))
            else:
                store.bootstrap_reviewer("test-reviewer","synthetic-example-24")
            with sqlite3.connect(path) as db:
                for table in ("itinerary_legs","itineraries","trip_places"):
                    db.execute("DROP TABLE "+table)
                db.execute(f"PRAGMA user_version={prior}")
                original=db.execute("SELECT * FROM entities ORDER BY bucket,entity_key").fetchall()
            store=SQLiteMarket(path,self.clock,mode)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],target)
                self.assertEqual(db.execute("SELECT * FROM entities ORDER BY bucket,entity_key").fetchall(),original)
            if mode=="demo":
                self.assertEqual(store.dispatch("GET","/requests",DEMO_ACTORS["rider-a"],{})[1][0]["id"],old["id"])
                self.assertEqual(self.submit(store)[0],201)
            else:
                status,_=store.pilot_dispatch("POST","/auth/login",None,
                        dict(username="test-reviewer",password="synthetic-example-24"))
                self.assertEqual(status,200)

    def test_abort_after_entity_and_audit_writes(self):
        before=self.counts()
        with sqlite3.connect(self.path) as db:
            db.execute("""CREATE TRIGGER fail_outbox BEFORE INSERT ON outbox
                          WHEN NEW.kind='ITINERARY_CREATED'
                          BEGIN SELECT RAISE(ABORT,'injected outbox failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):self.submit()
        self.assertEqual(before,self.counts())
