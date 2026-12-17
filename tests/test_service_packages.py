# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from datetime import datetime, timezone, timedelta
from backend.app import App, MemoryStore, Problem
from backend.pricing import sandbox_quote, MIN_MARGIN, HOURLY_NET
from backend.schedule import interval

class PackageTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,13,18,tzinfo=timezone.utc)
        self.app=App(MemoryStore(),lambda:self.now)
        self.p=('p','passenger'); self.d=('d','driver')
        self.data=dict(airport='IAH',zone='Katy',direction='TO_AIRPORT',pickup_at=(self.now+timedelta(hours=1)).isoformat(),vehicle='COMFORT',seats=2,bags=2)
    def quote(self,**kw): return self.app.dispatch('POST','/pricing/quote',self.p,{**self.data,**kw})[1]
    def book(self,q,**kw): return self.app.dispatch('POST','/bookings',self.p,{'quote_id':q['quote_id'],**kw})[1]
    def test_catalogue(self):
        c=self.app.dispatch('GET','/service-packages',self.p,{})[1]; self.assertEqual(set(c['packages']),{'STANDARD','BUSINESS','EXECUTIVE'})
    def test_legacy_default(self):
        self.assertEqual(self.quote()['pricing'],self.quote(service_package='STANDARD')['pricing'])
    def test_price_reserve_and_floor(self):
        for tier,vehicle,reserve,fee in [('STANDARD','SEDAN',0,0),('BUSINESS','COMFORT',15,2000),('EXECUTIVE','PREMIUM',30,5000)]:
            s=self.quote(service_package=tier,vehicle=vehicle)['pricing']
            self.assertEqual(s['package_fee_cents'],fee);self.assertEqual(s['duration_min'],60+reserve)
            self.assertGreaterEqual(s['driver_net_hourly_cents'],HOURLY_NET); self.assertGreaterEqual(s['platform_margin_cents'],MIN_MARGIN)
            self.assertEqual(s['transport_cents'],s['driver_payout_cents']+s['commission_cents'])
            self.assertEqual(s['transport_cents'],sum(s[k] for k in ['base_cents','distance_cents','time_cents','minimum_adjustment_cents','uplift_cents','stop_cents','package_fee_cents','floor_adjustment_cents'])-s['requested_discount_cents'])
    def test_upgrade_same_vehicle(self):
        self.assertGreater(self.quote(service_package='BUSINESS')['pricing']['total_cents'],self.quote()['pricing']['total_cents'])
    def test_invalid_vehicle_and_tier(self):
        for kw in [dict(service_package='BUSINESS',vehicle='SEDAN'),dict(service_package='EXECUTIVE',vehicle='COMFORT'),dict(service_package='FAKE'),dict(service_package=[]),dict(service_package='EXECUTIVE',vehicle='PREMIUM',seats=5)]:
            with self.assertRaises(Problem): self.quote(**kw)
    def test_tampering(self):
        for kw in [dict(package_fee_cents=1),dict(package_reserve_min=0),dict(reward_cents=2000)]:
            with self.assertRaises(Problem): self.quote(**kw)
        with self.assertRaises(Problem): self.book(self.quote(service_package='BUSINESS'),service_package='STANDARD')
    def test_persistence_and_replay(self):
        q=self.quote(service_package='BUSINESS');b=self.book(q); self.assertEqual(b['service_package'],'BUSINESS');self.assertEqual(b,self.book(q)); self.assertEqual(b['pricing'],q['pricing'])
        result=self.app.dispatch('GET','/bookings',self.d,{})[1];self.assertEqual(result[0]['service_package'],'BUSINESS')
    def test_reserve_conflict(self):
        a=self.book(self.quote(service_package='BUSINESS'));self.app.dispatch('POST','/bookings/'+a['id']+'/accept',self.d,{})
        later=(self.now+timedelta(hours=1,minutes=85)).isoformat()
        b=self.book(self.quote(pickup_at=later));
        with self.assertRaises(Problem): self.app.dispatch('POST','/bookings/'+b['id']+'/accept',self.d,{})
    def test_scenario_restriction(self):
        with self.assertRaises(Problem): self.app.dispatch('POST','/pricing/scenarios',self.p,{**self.data,'service_package':'BUSINESS'})
    def test_no_package_reprice_on_cancel(self):
        b=self.book(self.quote(service_package='EXECUTIVE',vehicle='PREMIUM'))
        self.app.dispatch('POST','/bookings/'+b['id']+'/accept',self.d,{})
        c=self.app.dispatch('POST','/bookings/'+b['id']+'/cancel',self.p,{})[1]
        self.assertEqual(c['pricing'],b['pricing']);self.assertEqual(c['cancellation_fee_cents'],(b['transport_cents']*25+50)//100)
