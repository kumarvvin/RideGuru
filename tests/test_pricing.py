# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from datetime import datetime,timezone,timedelta
from backend.pricing import calculate,scenario_options,peak,VEHICLES,MIN_MARGIN,HOURLY_NET
from backend.app import App,MemoryStore,Problem

class PricingTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,11,18,tzinfo=timezone.utc)
        self.data=dict(vehicle='SEDAN',pickup=self.now,miles10=450,drive_min=60,seats=1,bags=1,airport_fee=300)
    def price(self,**kw): return calculate(**{**self.data,**kw})
    def test_distance_monotonic(self): self.assertGreater(self.price(miles10=500)['total_cents'],self.price()['total_cents'])
    def test_time_monotonic(self): self.assertGreater(self.price(drive_min=90)['total_cents'],self.price()['total_cents'])
    def test_peak(self):
        self.assertEqual(peak(datetime(2026,12,11,13,tzinfo=timezone.utc)),('COMMUTE',800))
        self.assertGreater(self.price(pickup=datetime(2026,12,11,13,tzinfo=timezone.utc))['total_cents'],self.price()['total_cents'])
    def test_dst(self): self.assertEqual(peak(datetime(2026,7,6,12,tzinfo=timezone.utc)),('COMMUTE',800))
    def test_weekend(self): self.assertEqual(peak(datetime(2026,12,12,13,tzinfo=timezone.utc)),('STANDARD',0))
    def test_overnight(self): self.assertEqual(peak(datetime(2026,12,12,7,tzinfo=timezone.utc)),('OVERNIGHT',800))
    def test_vehicle(self): self.assertGreater(self.price(vehicle='SUV')['total_cents'],self.price()['total_cents'])
    def test_private_seats_not_multiplied(self): self.assertEqual(self.price(seats=4)['total_cents'],self.price()['total_cents'])
    def test_capacity(self):
        for kw in [dict(seats=5),dict(bags=5),dict(vehicle='XL',seats=6,bags=6)]:
            with self.assertRaises(ValueError): self.price(**kw)
    def test_stop(self): self.assertGreater(self.price(stops=1,stop_wait_min=15,detour_miles10=20,detour_min=5)['total_cents'],self.price()['total_cents'])
    def test_bad_stop(self):
        with self.assertRaises(ValueError): self.price(stop_wait_min=10)
        with self.assertRaises(ValueError): self.price(stops=1,stop_wait_min=61)
    def test_demand_cap(self):
        with self.assertRaises(ValueError): self.price(demand_bps=1201)
    def test_passthrough(self):
        s=self.price(tolls=500);self.assertEqual(s['total_cents']-s['transport_cents'],800)
    def test_floor_and_accounting_grid(self):
        for v in VEHICLES:
            for m in [20,110,450,1000]:
                for mode in ['PRIVATE','PREFERRED','PAIR','FLASH','POOL','FLEX']:
                    s=self.price(vehicle=v,miles10=m,mode=mode,drive_min=max(5,m//8))
                    self.assertGreaterEqual(s['driver_net_hourly_cents'],HOURLY_NET)
                    self.assertGreaterEqual(s['platform_margin_cents'],MIN_MARGIN)
                    self.assertEqual(s['transport_cents'],s['driver_payout_cents']+s['commission_cents'])
                    self.assertEqual(s['transport_cents'],s['base_cents']+s['distance_cents']+s['time_cents']+s['minimum_adjustment_cents']+s['uplift_cents']+s['stop_cents']-s['requested_discount_cents']+s['floor_adjustment_cents'])
    def test_flash_conditional(self):
        s=scenario_options('IAH','Katy',self.now);self.assertTrue(s['flash']['conditional']);self.assertLess(s['flash']['total_cents'],s['private']['total_cents'])
    def test_pool_reconciliation(self):
        q=scenario_options('IAH','Katy',self.now)['pool'];self.assertEqual(sum(q['party_totals_cents']),q['total_cents']); self.assertGreaterEqual(q['platform_margin_cents'],2*MIN_MARGIN)
    def test_pool_capacity(self): self.assertIsNone(scenario_options('IAH','Katy',self.now,seats=3)['pool'])

class QuoteTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,11,18,tzinfo=timezone.utc);self.app=App(MemoryStore(),lambda:self.now);self.p=('p','passenger')
        self.data=dict(airport='IAH',zone='Katy',direction='TO_AIRPORT',pickup_at=(self.now+timedelta(hours=2)).isoformat())
    def quote(self,**extra): return self.app.dispatch('POST','/pricing/quote',self.p,{**self.data,**extra})[1]
    def book(self,q,actor=None,**extra): return self.app.dispatch('POST','/bookings',actor or self.p,dict(quote_id=q['quote_id'],**extra))
    def test_lock_and_replay(self):
        q=self.quote(stops=1,stop_wait_min=15);a=self.book(q);b=self.book(q,request_id='otherkey123')
        self.assertEqual((a[0],b[0]),(201,200));self.assertEqual(a[1]['id'],b[1]['id']);self.assertEqual(a[1]['fare_cents'],q['pricing']['total_cents']);self.assertEqual(a[1]['duration_min'],80)
    def test_quote_owner(self):
        with self.assertRaises(Problem): self.book(self.quote(),('other','passenger'))
    def test_expiry(self):
        q=self.quote();self.now+=timedelta(minutes=10)
        with self.assertRaises(Problem): self.book(q)
    def test_no_tamper(self):
        with self.assertRaises(Problem): self.book(self.quote(),fare_cents=1)
        with self.assertRaises(Problem): self.quote(demand_bps=1200)
        with self.assertRaises(Problem): self.quote(mode='FLASH')
    def test_hidden_quote(self):
        self.quote();self.assertEqual(self.app.dispatch('GET','/bookings',self.p,{})[1],[])
    def test_no_driver_quote(self):
        with self.assertRaises(Problem): self.app.dispatch('POST','/pricing/quote',('d','driver'),self.data)
    def test_scenarios_non_bookable(self):
        self.assertFalse(self.app.dispatch('POST','/pricing/scenarios',self.p,self.data)[1]['bookable'])
