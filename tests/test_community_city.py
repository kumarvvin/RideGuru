# SPDX-License-Identifier: AGPL-3.0-only
import json
import unittest
from datetime import datetime, timedelta, timezone
from itertools import permutations
from pathlib import Path

from backend.app import Problem
from backend.city_routes import ZONES, estimate
from backend.community_market import CommunityMarket, DEMO_ACTORS
from backend.community_recovery import reposition_minutes, TURNAROUND_MIN
from backend.local_routing import route_preview


class CityTest(unittest.TestCase):
    def setUp(self):
        now = datetime(2026,12,17,18,tzinfo=timezone.utc)
        self.market = CommunityMarket(lambda:now)
        self.payload = dict(request_id="city-0001", airport=None, direction="CITY",
                            zone="Katy", destination_zone="Downtown", vehicle="SEDAN",
                            seats=2, bags=1, pickup_at=(now+timedelta(hours=2)).isoformat())

    def create(self, **changes):
        return self.market.dispatch("POST","/requests",DEMO_ACTORS["rider-a"],
                                    {**self.payload,**changes})[1]

    def test_all_pairs_match_browser_and_server(self):
        html = (Path(__file__).resolve().parents[1]/"web/community.html").read_text(encoding="utf8")
        table = json.loads(html.split("const cityRoutes=",1)[1].split(";",1)[0])
        self.assertEqual(set(table),ZONES)
        for a in ZONES:
            self.assertEqual(set(table[a]),ZONES-{a})
        for n,(a,b) in enumerate(permutations(sorted(ZONES),2)):
            market = CommunityMarket(self.market.clock)
            r = market.create("rider-a",{**self.payload,"zone":a,"destination_zone":b})
            self.assertEqual(table[a][b],[r["distance_miles10"],r["duration_min"]])
            self.assertEqual(estimate(a,b),estimate(b,a))
            self.assertEqual(route_preview(r)["destination"],b)
        self.assertEqual(n+1,72)

    def test_invalid_pairs_and_mixed_fields(self):
        for changes in [dict(destination_zone=x) for x in ("Katy","IAH","unknown",[],None)]+[
                dict(zone="HOU"),dict(airport="IAH"),dict(direction="TO_AIRPORT",airport="IAH")]:
            with self.assertRaises(Problem) as error:
                self.create(**changes)
            self.assertEqual(error.exception.status,400)

    def test_retry_preserves_destination_and_privacy(self):
        ride = self.create()
        self.assertEqual(self.create()["id"],ride["id"])
        with self.assertRaises(Problem) as error:
            self.create(destination_zone="Cypress")
        self.assertEqual(error.exception.status,409)
        invites=self.market.dispatch("GET","/invitations",DEMO_ACTORS["driver-a"],{})[1]
        self.assertEqual(len(invites),1)
        self.assertEqual(invites[0]["destination_zone"],"Downtown")
        self.assertFalse({"passenger","request_id","pickup_at"}.intersection(invites[0]))

    def test_mixed_repositioning(self):
        airport=dict(direction="TO_AIRPORT",zone="Downtown",airport="IAH")
        self.assertEqual(reposition_minutes(self.payload,airport),TURNAROUND_MIN)
        self.assertEqual(reposition_minutes(airport,self.payload),TURNAROUND_MIN+60)
        self.assertEqual(reposition_minutes(self.payload,self.payload),
                         TURNAROUND_MIN+estimate("Downtown","Katy")[1])
        self.assertIsNone(reposition_minutes(dict(airport,airport="HOU"),
                                            dict(self.payload,zone="Clear Lake")))

    def test_permit_exception_does_not_apply_to_airport(self):
        profile=self.market._profiles["driver-a"]
        profile["vehicle"]["airport_authorized_until"]={}
        ride=self.create()
        self.assertTrue(self.market._eligible("driver-a",ride))
        self.assertFalse(self.market._eligible("driver-a",dict(ride,airport="IAH",direction="TO_AIRPORT")))
        profile["safety_hold"]=True
        self.assertFalse(self.market._eligible("driver-a",ride))
