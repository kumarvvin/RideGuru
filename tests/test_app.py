# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from datetime import datetime,timezone,timedelta
from backend.app import App, MemoryStore, Problem, cancellation_fee, claims_actor

class BookingTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,11,15,tzinfo=timezone.utc)
        self.app=App(MemoryStore(),lambda:self.now)
        self.p=('p','passenger'); self.d=('d','driver')
    def new(self,mins=120,direction='TO_AIRPORT',actor=None):
        return self.app.dispatch('POST','/bookings',actor or self.p,{'airport':'IAH','zone':'Katy','direction':direction,'pickup_at':(self.now+timedelta(minutes=mins)).isoformat()})[1]
    def action(self,b,name,actor): return self.app.dispatch('POST',f"/bookings/{b['id']}/{name}",actor,{})[1]
    def test_create_and_accept(self):
        b=self.new(); self.assertGreater(b['fare_cents'],0); self.assertEqual(b['fare_cents'],b['pricing']['total_cents']); self.assertEqual(self.action(b,'accept',self.d)['status'],'ASSIGNED')
    def test_duplicate_accept(self):
        b=self.new(); self.action(b,'accept',self.d)
        with self.assertRaises(Problem) as e: self.action(b,'accept',('d2','driver'))
        self.assertEqual(e.exception.status,409)
    def test_passenger_cannot_accept(self):
        with self.assertRaises(Problem): self.action(self.new(),'accept',self.p)
    def test_other_passenger_private(self):
        b=self.new(); self.assertEqual(self.app.dispatch('GET','/bookings',('other','passenger'),{})[1],[])
        with self.assertRaises(Problem): self.app.dispatch('GET',f"/bookings/{b['id']}",('other','passenger'),{})
    def test_offer_redacts_passenger(self):
        self.new(); self.assertNotIn('passenger_id',self.app.dispatch('GET','/bookings',self.d,{})[1][0])
    def test_driver_cancel_reopens(self):
        b=self.new(); self.action(b,'accept',self.d); b=self.action(b,'cancel',self.d); self.assertEqual(b['status'],'REQUESTED'); self.assertIsNone(b['driver_id'])
    def test_cancel_fee_boundaries(self):
        for mins,fee in [(61,0),(60,25),(31,25),(30,50),(1,50),(0,75)]:
            b=self.new(max(1,mins)); b=self.action(b,'accept',(f'd{mins}','driver')); b['pickup_at']=(self.now+timedelta(minutes=mins)).isoformat(); self.assertEqual(cancellation_fee(b,self.now),(b['transport_cents']*fee+50)//100)
    def test_unassigned_cancellation_free(self): self.assertEqual(self.action(self.new(20),'cancel',self.p)['cancellation_fee_cents'],0)
    def test_match_and_reject_tight_buffer(self):
        a=self.new(); good=self.new(205,'FROM_AIRPORT',('p2','passenger')); self.new(190,'FROM_AIRPORT',('p3','passenger'))
        result=self.app.dispatch('GET',f"/bookings/{a['id']}/matches",self.d,{})[1]; self.assertEqual([r['booking']['id'] for r in result],[good['id']])
    def test_invalid_past_time(self):
        with self.assertRaises(Problem): self.new(-1)
    def test_cognito_groups_required(self):
        self.assertIsNone(claims_actor({'requestContext':{'authorizer':{'jwt':{'claims':{'sub':'u'}}}}}))
    def test_stale_write(self):
        b=self.new(); self.action(b,'accept',self.d)
        with self.assertRaises(Problem): self.app.store.update(b,1)
    def test_no_auth(self):
        with self.assertRaises(Problem) as e: self.app.dispatch('GET','/bookings',None,{})
        self.assertEqual(e.exception.status,401)
if __name__=='__main__': unittest.main()
