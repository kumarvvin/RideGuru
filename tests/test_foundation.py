# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone,timedelta
from backend.app import App,MemoryStore,Problem,claims_actor,DynamoStore

class FoundationTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,11,15,tzinfo=timezone.utc)
        self.app=App(MemoryStore(),lambda:self.now)
        self.d=('driver','driver'); self.p=('passenger','passenger')
    def body(self,minutes=120,direction='TO_AIRPORT',**extra):
        return dict(airport='IAH',zone='Katy',direction=direction,pickup_at=(self.now+timedelta(minutes=minutes)).isoformat(),**extra)
    def create(self,minutes=120,direction='TO_AIRPORT',**extra):
        return self.app.dispatch('POST','/bookings',self.p,self.body(minutes,direction,**extra))[1]
    def action(self,b,action,actor=None):
        return self.app.dispatch('POST',f"/bookings/{b['id']}/{action}",actor or self.d,{})[1]
    def package(self,a,b):
        return self.app.dispatch('POST','/packages/accept',self.d,{'booking_ids':[a['id'],b['id']]})[1]
    def test_overlap(self):
        a,b=self.create(),self.create(160); self.action(a,'accept')
        with self.assertRaises(Problem): self.action(b,'accept')
        self.assertEqual(self.app.store.get(b['id'])['status'],'REQUESTED')
    def test_release_reservation(self):
        a,b=self.create(),self.create(); self.action(a,'accept'); self.action(a,'cancel',self.p)
        self.assertEqual(self.action(b,'accept')['status'],'ASSIGNED')
    def test_accept_pair(self):
        a,b=self.create(),self.create(205,'FROM_AIRPORT'); self.assertEqual([r['status'] for r in self.package(a,b)],['ASSIGNED','ASSIGNED'])
    def test_pair_rollback(self):
        a,b,c=self.create(),self.create(205,'FROM_AIRPORT'),self.create(205)
        self.action(c,'accept')
        with self.assertRaises(Problem): self.package(a,b)
        self.assertEqual(self.app.store.get(a['id'])['status'],'REQUESTED')
        self.assertEqual(self.app.store.get(b['id'])['status'],'REQUESTED')
    def test_pair_taken(self):
        a,b=self.create(),self.create(205,'FROM_AIRPORT'); self.action(b,'accept',('other','driver'))
        with self.assertRaises(Problem): self.package(a,b)
        self.assertEqual(self.app.store.get(a['id'])['status'],'REQUESTED')
    def test_concurrent_accept_conflict(self):
        a,b=self.create(),self.create()
        def attempt(r):
            try: self.action(r,'accept'); return 200
            except Problem as e: return e.status
        with ThreadPoolExecutor(max_workers=2) as pool: self.assertEqual(sorted(pool.map(attempt,[a,b])),[200,409])
    def test_idempotency(self):
        data=self.body(request_id='unique-key-1')
        a=self.app.dispatch('POST','/bookings',self.p,data)
        b=self.app.dispatch('POST','/bookings',self.p,data)
        self.assertEqual((a[0],b[0]),(201,200)); self.assertEqual(a[1]['id'],b[1]['id'])
        data['seats']=2
        with self.assertRaises(Problem): self.app.dispatch('POST','/bookings',self.p,data)
    def test_idempotency_scoped_to_passenger(self):
        data=self.body(request_id='unique-key-2')
        a=self.app.dispatch('POST','/bookings',self.p,data)[1]
        b=self.app.dispatch('POST','/bookings',('other','passenger'),data)[1]
        self.assertNotEqual(a['id'],b['id'])
    def test_no_schedule_exposure(self):
        a=self.create(); self.action(a,'accept'); self.assertEqual(len(self.app.store.all()),1)
    def test_late_release_recovery(self):
        a=self.create(); self.action(a,'accept'); self.now+=timedelta(minutes=121)
        self.assertEqual(self.action(a,'cancel')['status'],'RECOVERY_REQUIRED')
    def test_dual_role_denied(self):
        self.assertIsNone(claims_actor({'requestContext':{'authorizer':{'jwt':{'claims':{'sub':'u','cognito:groups':'[driver, passenger]'}}}}}))
    def test_transaction_serialization(self):
        import boto3
        from botocore.stub import Stubber,ANY
        from unittest.mock import Mock
        store=DynamoStore.__new__(DynamoStore); store.table=Mock(name='table');store.table.name='SandboxTable'
        store.get=lambda k:None
        store.client=boto3.client('dynamodb',region_name='us-east-1',aws_access_key_id='test',aws_secret_access_key='test')
        a=self.create(); a.update(status='ASSIGNED',driver_id='driver',version=2)
        from boto3.dynamodb.types import TypeSerializer
        ts=TypeSerializer()
        from backend.schedule import plan
        schedule=plan({'id':'schedule#driver','version':0},[a],[],self.now)
        expected={'TransactItems':[{'Put':{'TableName':'SandboxTable','Item':{k:ts.serialize(v) for k,v in a.items()},'ConditionExpression':'#v = :v','ExpressionAttributeNames':{'#v':'version'},'ExpressionAttributeValues':{':v':{'N':'1'}}}}, {'Put':{'TableName':'SandboxTable','Item':{k:ts.serialize(v) for k,v in schedule.items()},'ConditionExpression':'attribute_not_exists(id)'}}]}
        with Stubber(store.client) as stub:
            stub.add_response('transact_write_items',{},expected); store.reserve('driver',[(a,1)],[a],[],self.now);stub.assert_no_pending_responses()
