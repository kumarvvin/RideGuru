# SPDX-License-Identifier: AGPL-3.0-only
"""Run only in the dedicated synthetic dev account. Creates/deletes test Cognito users.
Synthetic ride records remain in the development table; no real data/payments.
"""
import argparse,json,secrets,uuid,urllib.request,urllib.error,boto3
from datetime import datetime,timezone,timedelta

def main():
    p=argparse.ArgumentParser();p.add_argument('--profile',required=True);p.add_argument('--account',required=True);p.add_argument('--region',default='us-east-1');p.add_argument('--stack',default='aeroloop-dev');a=p.parse_args()
    s=boto3.Session(profile_name=a.profile,region_name=a.region); identity=s.client('sts').get_caller_identity()
    if identity['Account']!=a.account or identity['Arn'].endswith(':root') or a.stack!='aeroloop-dev': raise SystemExit('Use intended non-root development account and aeroloop-dev stack')
    out={o['OutputKey']:o['OutputValue'] for o in s.client('cloudformation').describe_stacks(StackName=a.stack)['Stacks'][0]['Outputs']}
    c=s.client('cognito-idp'); pool=out['UserPoolId']; client=out['ClientId']; api=out['ApiUrl']; users=[]
    def token(role):
        email=f'smoke-{uuid.uuid4().hex}@example.invalid'; password='Az1!'+secrets.token_urlsafe(24)
        u=c.admin_create_user(UserPoolId=pool,Username=email,UserAttributes=[{'Name':'email','Value':email}],TemporaryPassword=password,MessageAction='SUPPRESS')['User']['Username'];users.append(u)
        c.admin_set_user_password(UserPoolId=pool,Username=u,Password=password,Permanent=True)
        c.admin_add_user_to_group(UserPoolId=pool,Username=u,GroupName=role)
        return c.admin_initiate_auth(UserPoolId=pool,ClientId=client,AuthFlow='ADMIN_USER_PASSWORD_AUTH',AuthParameters={'USERNAME':u,'PASSWORD':password})['AuthenticationResult']['IdToken']
    def call(path,token=None,body=None,expected=200):
        headers={'Content-Type':'application/json'}
        if token: headers['Authorization']='Bearer '+token
        req=urllib.request.Request(api+path,data=json.dumps(body).encode() if body is not None else None,headers=headers)
        try:
            with urllib.request.urlopen(req,timeout=20) as r: code,data=r.status,json.load(r)
        except urllib.error.HTTPError as e: code,data=e.code,json.load(e)
        if code!=expected: raise RuntimeError(f'{path}: expected {expected}, got {code}')
        return data
    try:
        call('/health');call('/bookings',expected=401);p1=token('passenger');p2=token('passenger');d=token('driver')
        now=datetime.now(timezone.utc)
        def create(t,mins,direction):return call('/bookings',t,{'airport':'IAH','zone':'Katy','direction':direction,'pickup_at':(now+timedelta(minutes=mins)).isoformat(),'request_id':uuid.uuid4().hex},201)
        x=create(p1,120,'TO_AIRPORT');y=create(p2,205,'FROM_AIRPORT');z=create(p2,125,'TO_AIRPORT')
        call('/packages/accept',d,{'booking_ids':[x['id'],y['id']]});call('/bookings/'+z['id']+'/accept',d,{},409)
        call('/bookings/'+x['id']+'/cancel',p1,{});call('/bookings/'+z['id']+'/accept',d,{})
        call('/bookings/'+z['id']+'/cancel',p2,{});call('/bookings/'+y['id']+'/cancel',p2,{})
        print('Cloud smoke checks passed: auth, bookings, package, conflict and cancellation.')
    finally:
        for u in users:
            try:c.admin_delete_user(UserPoolId=pool,Username=u)
            except Exception:print('Test user cleanup failed; review dev Cognito pool.')
if __name__=='__main__':main()
