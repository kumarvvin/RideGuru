# SPDX-License-Identifier: AGPL-3.0-only
"""Development slice. No real rides, charges, GPS, or provider calls."""
import json, os, re, threading, uuid, hashlib, copy
try:
    from .service_packages import PACKAGES, catalogue
    from .return_optimizer import plan_return
    from .schedule import plan
    from .eligibility import evaluate, POLICY_VERSION
    from .pricing import sandbox_quote, scenario_options, VEHICLES, ROUTES
except ImportError:
    from service_packages import PACKAGES, catalogue
    from return_optimizer import plan_return
    from schedule import plan
    from eligibility import evaluate, POLICY_VERSION
    from pricing import sandbox_quote, scenario_options, VEHICLES, ROUTES
from datetime import datetime, timezone, timedelta
from decimal import Decimal

class Problem(Exception):
    def __init__(self,status,message): self.status,self.message=status,message

class MemoryStore:
    def __init__(self): self.items={}; self.lock=threading.Lock()
    def put(self,item):
        with self.lock:
            if item['id'] in self.items: raise Problem(409,'Booking already exists')
            self.items[item['id']]=dict(item)
        return item
    def get(self,key):
        with self.lock: return dict(self.items[key]) if key in self.items else None
    def all(self):
        with self.lock: return [copy.deepcopy(v) for v in self.items.values() if v.get("kind") not in ("SCHEDULE","QUOTE","DRIVER_PROFILE")]
    def update(self,item,expected):
        with self.lock:
            if self.items.get(item['id'],{}).get('version')!=expected: raise Problem(409,'Booking changed; refresh and retry')
            self.items[item['id']]=dict(item)
        return item

    def reserve(self,driver,changes,add,remove,now):
        with self.lock:
            key='schedule#'+driver
            schedule=self.items.get(key,{'id':key,'version':0,'reservations':[]})
            for item,expected in changes:
                if self.items.get(item['id'],{}).get('version')!=expected:
                    raise Problem(409,'Booking changed; refresh and retry')
            try: updated=plan(schedule,add,remove,now)
            except ValueError as e: raise Problem(409,str(e)) from e
            for item,_ in changes: self.items[item['id']]=copy.deepcopy(item)
            self.items[key]=updated

class DynamoStore:
    def __init__(self,table):
        import boto3
        self.table=boto3.resource('dynamodb').Table(table)
        self.client=boto3.client('dynamodb')
    def put(self,item):
        from botocore.exceptions import ClientError
        try: self.table.put_item(Item=item,ConditionExpression='attribute_not_exists(id)')
        except ClientError as e:
            if e.response['Error']['Code']=='ConditionalCheckFailedException': raise Problem(409,'Booking already exists') from e
            raise
        return item
    def get(self,key): return self.table.get_item(Key={'id':key},ConsistentRead=True).get('Item')
    def all(self):
        # Pilot only; use indexed corridor/time queries before scale.
        out=[]; kw={}
        while True:
            page=self.table.scan(**kw); out.extend(b for b in page['Items'] if b.get('kind') not in ('SCHEDULE','QUOTE','DRIVER_PROFILE'))
            if 'LastEvaluatedKey' not in page: return out
            kw={'ExclusiveStartKey':page['LastEvaluatedKey']}
    def update(self,item,expected):
        from botocore.exceptions import ClientError
        try: self.table.put_item(Item=item,ConditionExpression='#v = :v',ExpressionAttributeNames={'#v':'version'},ExpressionAttributeValues={':v':expected})
        except ClientError as e:
            if e.response['Error']['Code']=='ConditionalCheckFailedException': raise Problem(409,'Booking changed; refresh and retry') from e
            raise
        return item

    def reserve(self,driver,changes,add,remove,now):
        from botocore.exceptions import ClientError
        key='schedule#'+driver
        schedule=self.get(key) or {'id':key,'version':0,'reservations':[]}
        try: updated=plan(schedule,add,remove,now)
        except ValueError as e: raise Problem(409,str(e)) from e
        from boto3.dynamodb.types import TypeSerializer
        serializer=TypeSerializer()
        def put(item,expected):
            args={'TableName':self.table.name,'Item':{k:serializer.serialize(v) for k,v in item.items()}}
            if expected==0: args['ConditionExpression']='attribute_not_exists(id)'
            else: args.update(ConditionExpression='#v = :v',ExpressionAttributeNames={'#v':'version'},ExpressionAttributeValues={':v':serializer.serialize(expected)})
            return {'Put':args}
        tx=[put(item,expected) for item,expected in changes]+[put(updated,int(schedule['version']))]
        try: self.client.transact_write_items(TransactItems=tx)
        except ClientError as e:
            if e.response['Error']['Code'] in ('TransactionCanceledException','TransactionConflictException','ConditionalCheckFailedException'):
                raise Problem(409,'Reservation changed; refresh and retry') from e
            raise

def dt(s):
    try:
        d=datetime.fromisoformat(s.replace('Z','+00:00'))
        if d.tzinfo is None: raise ValueError()
        return d.astimezone(timezone.utc)
    except (ValueError,AttributeError,TypeError,OverflowError): raise Problem(400,'Use an ISO-8601 timestamp with timezone')

def integer(x,lo,hi,name):
    if type(x) is not int or not lo<=x<=hi: raise Problem(400,f'{name} must be an integer between {lo} and {hi}')
    return x

def string(x,allowed,name):
    if x not in allowed: raise Problem(400,f'Invalid {name}')
    return x

def public(b):
    return {k:b[k] for k in ['id','airport','zone','direction','pickup_at','duration_min','seats','bags','fare_cents','status','version','vehicle','driver_payout_cents','service_package'] if k in b}

def cancellation_fee(b,now):
    if not b.get('driver_id'): return 0
    minutes=(dt(b['pickup_at'])-now).total_seconds()/60
    pct=0 if minutes>60 else 25 if minutes>30 else 50 if minutes>0 else 75
    return (int(b.get('transport_cents',b['fare_cents']))*pct+50)//100

def candidates(anchor,bookings):
    """Conservative same-zone opposite-direction suggestions, not guaranteed assignments."""
    out=[]
    if anchor['status'] not in ('REQUESTED','ASSIGNED'): return out
    for b in bookings:
        if b['id']==anchor['id'] or b['status']!='REQUESTED' or b['airport']!=anchor['airport'] or b['zone']!=anchor['zone'] or b['direction']==anchor['direction']: continue
        a,c=sorted([anchor,b],key=lambda r:dt(r['pickup_at']))
        if a['direction']!='TO_AIRPORT': continue
        gap=(dt(c['pickup_at'])-dt(a['pickup_at'])).total_seconds()/60-int(a['duration_min'])
        if 20<=gap<=90:
            out.append({'booking':public(b),'airport_buffer_min':int(gap),'combined_fare_cents':int(anchor['fare_cents'])+int(b['fare_cents'])})
    return sorted(out,key=lambda x:x['airport_buffer_min'])

class App:
    def __init__(self,store,clock=lambda:datetime.now(timezone.utc),enforce_eligibility=False):
        self.store,self.clock,self.enforce_eligibility=store,clock,enforce_eligibility
    def check_eligibility(self,uid,rides):
        if not self.enforce_eligibility: return
        profile=self.store.get('driver#'+uid)
        for ride in rides:
            reasons=evaluate(profile,ride,self.clock())
            if reasons: raise Problem(409,'Driver/vehicle ineligible: '+', '.join(reasons))
    def dispatch(self,method,path,actor,body):
        if path=='/health' and method=='GET': return 200,{'status':'ok','mode':'development-only'}
        if not actor: raise Problem(401,'Authentication required')
        uid,role=actor
        if method=='GET' and path=='/service-packages': return 200,catalogue()
        if method=='POST' and path=='/driver/return-plan':
            if role!='driver': raise Problem(403,'Driver role required')
            if set(body)-{'airport','destination','vehicle','ready_at','deadline_at','max_wait_min','time_value_cents'}: raise Problem(400,'Unsupported return planning input')
            ready=dt(body.get('ready_at')); deadline=dt(body.get('deadline_at'))
            if ready<self.clock()-timedelta(minutes=1) or deadline>self.clock()+timedelta(days=7): raise Problem(400,'Plan within the next seven days')
            max_wait=integer(body.get('max_wait_min',60),0,180,'max_wait_min')
            hourly=integer(body.get('time_value_cents',2000),0,10000,'time_value_cents')
            rows=self.store.all()
            if self.enforce_eligibility:
                profile=self.store.get('driver#'+uid)
                rows=[r for r in rows if not evaluate(profile,r,self.clock())]
            schedule=self.store.get('schedule#'+uid) or {}
            try:
                result=plan_return(airport=body.get('airport'),destination=body.get('destination'),vehicle=body.get('vehicle'),ready=ready,deadline=deadline,max_wait=max_wait,hourly=hourly,bookings=rows,driver_id=uid,reservations=schedule.get('reservations',[]))
            except (ValueError,TypeError,KeyError) as e: raise Problem(400,str(e)) from e
            return 200,result
        if method=='POST' and path in ('/pricing/quote','/pricing/scenarios','/bookings'):
            if role!='passenger': raise Problem(403,'Passenger role required')
            # A quote is immutable, owner-scoped, single-use and server-calculated.
            quote_id=body.get('quote_id') if path=='/bookings' else None
            if quote_id is not None:
                if not isinstance(quote_id,str) or not re.fullmatch(r'[a-f0-9-]{36}',quote_id): raise Problem(400,'Invalid quote ID')
                q=self.store.get('quote#'+quote_id)
                if not q or q.get('kind')!='QUOTE' or q.get('passenger_id')!=uid: raise Problem(404,'Quote not found')
                if set(body)-{'quote_id','request_id'}: raise Problem(400,'A locked quote cannot be modified')
                existing=self.store.get(quote_id)
                if existing: return 200,existing
                if dt(q['expires_at'])<=self.clock(): raise Problem(409,'Quote expired; request a new quote')
                details=q['details']; price=q['pricing']; pickup=dt(details['pickup_at'])
            else:
                airport=string(body.get('airport'),('IAH','HOU'),'airport'); zone=string(body.get('zone'),tuple(ROUTES[airport]),'zone')
                direction=string(body.get('direction'),('TO_AIRPORT','FROM_AIRPORT'),'direction')
                pickup=dt(body.get('pickup_at'))
                vehicle=string(body.get('vehicle','SEDAN'),tuple(VEHICLES),'vehicle')
                service_package=string(body.get('service_package','STANDARD'),tuple(PACKAGES),'service_package')
                seats=integer(body.get('seats',1),1,6,'seats'); bags=integer(body.get('bags',1),0,8,'bags')
                stops=integer(body.get('stops',0),0,5,'stops'); wait=integer(body.get('stop_wait_min',0),0,180,'stop_wait_min')
                # Reject client-supplied fares, route metrics, discounts and demand.
                allowed={'airport','zone','direction','pickup_at','vehicle','seats','bags','stops','stop_wait_min','request_id','service_package'}
                if set(body)-allowed: raise Problem(400,'Unsupported pricing input; fares and route data are server-calculated')
                details=dict(airport=airport,zone=zone,direction=direction,pickup_at=pickup.isoformat(),vehicle=vehicle,seats=seats,bags=bags,stops=stops,stop_wait_min=wait,service_package=service_package)
                try: price=sandbox_quote(airport,zone,pickup,vehicle,seats,bags,stops,wait,service_package)
                except ValueError as e: raise Problem(400,str(e)) from e
                if path=='/pricing/scenarios':
                    if service_package!='STANDARD': raise Problem(400,'Conditional savings scenarios currently support Standard only')
                    if stops or wait: raise Problem(400,'Conditional scenario comparison currently requires a direct ride')
                    return 200,{'bookable':False,'options':scenario_options(airport,zone,pickup,vehicle,seats,bags),'note':'Hypothetical only; no verified matching inventory'}
                if path=='/pricing/quote':
                    if pickup<=self.clock() or pickup>self.clock()+timedelta(days=90): raise Problem(400,'Pickup must be within the next 90 days')
                    qid=str(uuid.uuid4()); expiry=min(self.clock()+timedelta(minutes=10),pickup)
                    self.store.put({'id':'quote#'+qid,'kind':'QUOTE','passenger_id':uid,'details':details,'pricing':price,'expires_at':expiry.isoformat(),'ttl':int((expiry+timedelta(days=1)).timestamp())})
                    return 201,{'quote_id':qid,'expires_at':expiry.isoformat(),'details':details,'pricing':price}
            key=body.get('request_id')
            if key is not None and (not isinstance(key,str) or not re.fullmatch(r'[a-zA-Z0-9_-]{8,80}',key)): raise Problem(400,'Invalid request_id')
            fingerprint_details=dict(details)
            if fingerprint_details.get('service_package')=='STANDARD': fingerprint_details.pop('service_package')
            fingerprint=hashlib.sha256(json.dumps(fingerprint_details,sort_keys=True).encode()).hexdigest()
            ride={'id':quote_id or (str(uuid.uuid5(uuid.NAMESPACE_URL,uid+':'+key)) if key else str(uuid.uuid4())), 'passenger_id':uid,**details,'duration_min':price['duration_min'],'fare_cents':price['total_cents'],'transport_cents':price['transport_cents'],'driver_payout_cents':price['driver_payout_cents'],'pricing':price,'status':'REQUESTED','version':1,'driver_id':None,'cancellation_fee_cents':0,'request_fingerprint':fingerprint}
            if key or quote_id:
                old=self.store.get(ride['id'])
                if old:
                    if old.get('passenger_id')==uid and old.get('request_fingerprint')==fingerprint: return 200,old
                    raise Problem(409,'request_id reused with different booking details')
            if pickup<=self.clock(): raise Problem(400,'Pickup must be in the future')
            if pickup>self.clock()+timedelta(days=90): raise Problem(400,'Sandbox bookings limited to 90 days ahead')
            try: return 201,self.store.put(ride)
            except Problem as e:
                if (key or quote_id) and e.status==409:
                    old=self.store.get(ride['id'])
                    if old and old.get('passenger_id')==uid and old.get('request_fingerprint')==fingerprint: return 200,old
                    raise Problem(409,'request_id reused with different booking details') from e
                raise
        if method=='POST' and path=='/packages/accept':
            if role!='driver': raise Problem(403,'Driver role required')
            ids=body.get('booking_ids')
            if not isinstance(ids,list) or len(ids)!=2 or not all(isinstance(x,str) and re.fullmatch(r'[a-f0-9-]{36}',x) for x in ids) or ids[0]==ids[1]: raise Problem(400,'Two distinct booking IDs required')
            rides=[self.store.get(x) for x in ids]
            if any(not r or r.get('status')!='REQUESTED' or dt(r['pickup_at'])<=self.clock() for r in rides): raise Problem(409,'Package no longer available')
            if not candidates(rides[0],[rides[1]]): raise Problem(409,'Rides are not a compatible two-way package')
            self.check_eligibility(uid,rides)
            changes=[]
            for r in rides:
                v=int(r['version']); r.update(status='ASSIGNED',driver_id=uid,version=v+1); changes.append((r,v))
            self.store.reserve(uid,changes,rides,[],self.clock())
            return 200,rides
        if method=='GET' and path=='/bookings':
            rows=self.store.all()
            if role=='passenger': return 200,[b for b in rows if b['passenger_id']==uid]
            if role=='driver': return 200,[b if b.get('driver_id')==uid else public(b) for b in rows if b.get('driver_id')==uid or b['status']=='REQUESTED' and dt(b['pickup_at'])>self.clock()]
            raise Problem(403,'Unsupported role')
        m=re.fullmatch(r'/bookings/([a-f0-9-]{36})(?:/(accept|cancel|matches))?',path)
        if not m: raise Problem(404,'Unknown endpoint')
        b=self.store.get(m[1]); action=m[2]
        if not b: raise Problem(404,'Booking not found')
        own=b['passenger_id']==uid and role=='passenger'; assigned=b.get('driver_id')==uid and role=='driver'
        if method=='GET' and action=='matches':
            if role!='driver' or (b['status']!='REQUESTED' and not assigned): raise Problem(403,'Not available')
            return 200,candidates(b,[r for r in self.store.all() if dt(r['pickup_at'])>self.clock()])
        if method=='GET' and action is None:
            if own or assigned: return 200,b
            if role=='driver' and b['status']=='REQUESTED': return 200,public(b)
            raise Problem(404,'Booking not found')
        if method!='POST': raise Problem(405,'Method not allowed')
        version=int(b['version'])
        if action=='accept':
            if role!='driver': raise Problem(403,'Driver role required')
            if b['status']!='REQUESTED' or dt(b['pickup_at'])<=self.clock(): raise Problem(409,'Ride unavailable')
            self.check_eligibility(uid,[b])
            b.update(status='ASSIGNED',driver_id=uid,version=version+1)
            self.store.reserve(uid,[(b,version)],[b],[],self.clock())
            return 200,b
        elif action=='cancel':
            if not (own or assigned): raise Problem(404,'Booking not found')
            if b['status'] not in ('REQUESTED','ASSIGNED'): raise Problem(409,'Booking already closed')
            previous_driver=b.get('driver_id')
            if own:
                b.update(status='CANCELLED',cancellation_fee_cents=cancellation_fee(b,self.clock()),version=version+1)
            else:
                b.update(status='REQUESTED' if dt(b['pickup_at'])>self.clock() else 'RECOVERY_REQUIRED',driver_id=None,version=version+1)
            if previous_driver:
                self.store.reserve(previous_driver,[(b,version)],[],[b['id']],self.clock())
                return 200,b
        else: raise Problem(404,'Unknown endpoint')
        return 200,self.store.update(b,version)

def claims_actor(event):
    claims=event.get('requestContext',{}).get('authorizer',{}).get('jwt',{}).get('claims',{})
    groups=claims.get('cognito:groups',[])
    if isinstance(groups,str): groups=re.findall(r'[\w-]+',groups)
    role='driver' if 'driver' in groups and 'passenger' not in groups else 'passenger' if 'passenger' in groups and 'driver' not in groups else None
    return (claims['sub'],role) if claims.get('sub') and role else None

def json_default(o):
    if isinstance(o,Decimal): return int(o) if o==o.to_integral_value() else float(o)
    raise TypeError(type(o).__name__)

_app=None
def handler(event,context):
    global _app
    if _app is None: _app=App(DynamoStore(os.environ['BOOKING_TABLE']),enforce_eligibility=os.getenv('ENFORCE_ELIGIBILITY','false').lower()=='true')
    try:
        if event.get('isBase64Encoded'): raise Problem(400,'JSON body required')
        raw=event.get('body') or '{}'
        if len(raw.encode('utf-8'))>16384: raise Problem(413,'Request too large')
        body=json.loads(raw)
        if not isinstance(body,dict): raise Problem(400,'JSON object required')
        code,data=_app.dispatch(event['requestContext']['http']['method'],event['rawPath'],claims_actor(event),body)
    except Problem as e: code,data=e.status,{'error':e.message}
    except (ValueError,TypeError): code,data=400,{'error':'Invalid JSON'}
    return {'statusCode':code,'headers':{'Content-Type':'application/json','Cache-Control':'no-store'},'body':json.dumps(data,default=json_default)}
