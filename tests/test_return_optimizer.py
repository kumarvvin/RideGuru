# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from datetime import datetime, timezone, timedelta
from backend.return_optimizer import plan_return, discount_preview
from backend.app import App, MemoryStore, Problem

class ReturnTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,11,18,tzinfo=timezone.utc)
    def ride(self,zone='Galveston',wait=60,payout=8000,status='REQUESTED',driver=None,**kw):
        return dict(id=zone+str(wait),airport='IAH',direction='FROM_AIRPORT',zone=zone,pickup_at=(self.now+timedelta(minutes=wait)).isoformat(),duration_min={'Galveston':90,'League City':65,'Downtown':35}.get(zone,55),vehicle='SEDAN',seats=2,bags=2,status=status,driver_id=driver,driver_payout_cents=payout,fare_cents=payout+1000,**kw)
    def plan(self,rides=(),**kw):
        return plan_return(**dict(dict(airport='IAH',destination='Galveston',vehicle='SEDAN',ready=self.now,deadline=self.now+timedelta(hours=4),max_wait=60,hourly=2000,bookings=rides,driver_id='d'),**kw))
    def test_empty(self):
        r=self.plan()['recommended'];self.assertEqual(r['kind'],'LEAVE_EMPTY');self.assertEqual(r['driver_net_cents'],-2840)
    def test_full_wait(self):
        r=self.plan([self.ride()])['recommended'];self.assertEqual(r['kind'],'FULL_RETURN');self.assertEqual(r['empty_miles10'],0);self.assertEqual(r['wait_min'],60);self.assertEqual(r['certainty'],'BOOKING_REQUEST_AVAILABLE');self.assertEqual(r['incremental_net_cents'],8000)
    def test_partial_beats_low_full(self):
        r=self.plan([self.ride(payout=4000),self.ride('League City',15,4500)])['recommended'];self.assertEqual(r['kind'],'PARTIAL_RETURN');self.assertEqual(r['empty_miles10'],220)
    def test_late_wait_filtered(self):
        self.assertEqual(len(self.plan([self.ride(wait=61)])['options']),1)
    def test_departure_deadline(self):
        self.assertEqual(len(self.plan([self.ride()],deadline=self.now+timedelta(minutes=120))['options']),1)
    def test_other_driver_not_available(self):
        self.assertEqual(len(self.plan([self.ride(status='ASSIGNED',driver='other')])['options']),1)
    def test_cancelled_not_available(self):
        self.assertEqual(len(self.plan([self.ride(status='CANCELLED')])['options']),1)
    def test_own_assignment_protected(self):
        r=self.ride(payout=100,status='ASSIGNED',driver='d'); self.assertEqual(self.plan([r])['recommended']['certainty'],'ASSIGNED_TO_YOU')
    def test_conflict_blocks(self):
        res=[dict(id='other',start=(self.now+timedelta(minutes=30)).isoformat(),end=(self.now+timedelta(minutes=100)).isoformat())];self.assertIsNone(self.plan([self.ride()],reservations=res)['recommended'])
    def test_stops_excluded(self):
        self.assertEqual(len(self.plan([self.ride(stops=1)])['options']),1)
    def test_vehicle_mismatch(self):
        ride=self.ride();ride['vehicle']='SUV';self.assertEqual(len(self.plan([ride])['options']),1)
    def test_no_low_value_wait(self):
        self.assertEqual(self.plan([self.ride(payout=500)])['recommended']['kind'],'LEAVE_EMPTY')
    def test_discount(self):
        p=discount_preview(vehicle='SEDAN',regular_transport_cents=11815,pass_through_cents=300,incremental_miles10=20,incremental_min=30)
        self.assertTrue(p['viable']);self.assertFalse(p['bookable']);self.assertGreaterEqual(p['quote']['platform_margin_cents'],100);self.assertGreaterEqual(p['quote']['driver_net_hourly_cents'],2000);self.assertLessEqual(p['savings_cents'],4135)
    def test_no_discount_if_uneconomic(self):
        self.assertFalse(discount_preview(vehicle='SEDAN',regular_transport_cents=3000,pass_through_cents=300,incremental_miles10=1000,incremental_min=120)['viable'])
    def test_api(self):
        app=App(MemoryStore(),lambda:self.now)
        _,ride=app.dispatch('POST','/bookings',('p','passenger'),dict(airport='IAH',zone='Galveston',direction='FROM_AIRPORT',pickup_at=(self.now+timedelta(minutes=60)).isoformat()))
        payload=dict(airport='IAH',destination='Galveston',vehicle='SEDAN',ready_at=self.now.isoformat(),deadline_at=(self.now+timedelta(hours=4)).isoformat())
        _,result=app.dispatch('POST','/driver/return-plan',('d','driver'),payload)
        self.assertEqual(result['recommended']['booking_id'],ride['id']);self.assertNotIn('passenger_id',result['recommended']);self.assertFalse(result['bookable']);self.assertEqual(app.store.get(ride['id'])['status'],'REQUESTED')
        with self.assertRaises(Problem): app.dispatch('POST','/driver/return-plan',('p','passenger'),payload)
    def test_unsupported_zone(self):
        app=App(MemoryStore(),lambda:self.now)
        with self.assertRaises(Problem): app.dispatch('POST','/bookings',('p','passenger'),dict(airport='HOU',zone='League City',direction='FROM_AIRPORT',pickup_at=(self.now+timedelta(minutes=60)).isoformat()))
