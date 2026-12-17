# SPDX-License-Identifier: AGPL-3.0-only
import unittest, copy
from datetime import datetime,timedelta,timezone
from backend.eligibility import evaluate, DRIVER_FLAGS, VEHICLE_FLAGS, CLEAN_FLAGS
from backend.app import App,MemoryStore,Problem
class EligibilityTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,11,18,tzinfo=timezone.utc)
        self.future=(self.now+timedelta(days=60)).isoformat()
        self.ride=dict(airport='IAH',vehicle='SEDAN',seats=2,bags=2,pickup_at=(self.now+timedelta(hours=2)).isoformat(),duration_min=60)
        self.profile=dict(id='driver#d',kind='DRIVER_PROFILE',status='APPROVED',age=30,safety_hold=False,**{k:True for k in DRIVER_FLAGS},**{k:self.future for k in ('license_until','background_until','driving_record_until','training_until')})
        self.profile['vehicle']=dict(**{k:True for k in VEHICLE_FLAGS},**{k:self.future for k in ('insurance_until','registration_until','inspection_until')},doors=4,passenger_seats=4,bag_capacity=4,bags_by_occupied_seats={'1':4,'2':4,'3':3,'4':2},model_year=2023,approved_classes=['SEDAN'],airport_authorized_until={'IAH':self.future})
        self.profile['cleanliness']=dict(checked_at=self.now.isoformat(),**{k:True for k in CLEAN_FLAGS})
    def test_approved(self): self.assertEqual(evaluate(self.profile,self.ride,self.now),[])
    def test_missing(self): self.assertEqual(evaluate(None,self.ride,self.now),['PROFILE_MISSING'])
    def test_driver_flags(self):
        for flag in DRIVER_FLAGS:
            p=copy.deepcopy(self.profile);p[flag]=False;self.assertIn(flag.upper(),evaluate(p,self.ride,self.now))
    def test_expiry_before_ride_end(self):
        self.profile['vehicle']['insurance_until']=(self.now+timedelta(hours=2,minutes=10)).isoformat();self.assertIn('INSURANCE_UNTIL',evaluate(self.profile,self.ride,self.now))
    def test_airport(self): self.assertIn('AIRPORT_AUTHORIZATION',evaluate(self.profile,{**self.ride,'airport':'HOU'},self.now))
    def test_dirty(self): self.profile['cleanliness']['interior_clean']=False;self.assertIn('INTERIOR_CLEAN',evaluate(self.profile,self.ride,self.now))
    def test_stale(self): self.profile['cleanliness']['checked_at']=(self.now-timedelta(hours=25)).isoformat();self.assertIn('CLEANLINESS_CHECK_STALE',evaluate(self.profile,self.ride,self.now))
    def test_capacity(self): self.assertIn('OCCUPIED_CARGO_CAPACITY',evaluate(self.profile,{**self.ride,'seats':4,'bags':4},self.now))
    def test_wrong_class(self): self.assertIn('VEHICLE_CLASS',evaluate(self.profile,{**self.ride,'vehicle':'SUV'},self.now))
    def test_vehicle_age(self): self.profile['vehicle']['model_year']=2009;self.assertIn('VEHICLE_AGE',evaluate(self.profile,self.ride,self.now))
    def test_safety_hold(self): self.profile['safety_hold']=True;self.assertIn('SAFETY_HOLD',evaluate(self.profile,self.ride,self.now))
    def test_accept_gate_and_privacy(self):
        store=MemoryStore();app=App(store,lambda:self.now,enforce_eligibility=True);p=('p','passenger');d=('d','driver')
        b=app.dispatch('POST','/bookings',p,{**{k:v for k,v in self.ride.items() if k!='duration_min'},'zone':'Katy','direction':'TO_AIRPORT'})[1]
        with self.assertRaises(Problem): app.dispatch('POST','/bookings/'+b['id']+'/accept',d,{})
        store.put(self.profile);self.assertEqual(len(app.dispatch('GET','/bookings',d,{})[1]),1)
        self.assertEqual(app.dispatch('POST','/bookings/'+b['id']+'/accept',d,{})[1]['status'],'ASSIGNED')
