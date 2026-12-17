# SPDX-License-Identifier: AGPL-3.0-only
"""Create a $100 account-wide monthly alert budget; no credentials stored."""
import argparse,re,boto3
from botocore.exceptions import ClientError

def main():
    p=argparse.ArgumentParser();p.add_argument('--profile',required=True);p.add_argument('--account',required=True);p.add_argument('--email',required=True);p.add_argument('--amount',type=int,default=100);args=p.parse_args()
    if args.amount<1 or not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',args.email): p.error('Invalid amount or alert email')
    s=boto3.Session(profile_name=args.profile,region_name='us-east-1');identity=s.client('sts').get_caller_identity()
    if identity['Account']!=args.account or identity['Arn'].endswith(':root'): raise SystemExit('Use the intended non-root AWS account role')
    c=s.client('budgets');name='AeroLoop-Development-Monthly'
    try:
        existing=c.describe_budget(AccountId=args.account,BudgetName=name)['Budget']
        print('Budget already exists:', existing['BudgetLimit'], '; check notification subscribers in AWS Billing. No changes made.');return
    except ClientError as e:
        if e.response['Error']['Code']!='NotFoundException': raise
    alerts=[{'Notification':{'NotificationType':kind,'ComparisonOperator':'GREATER_THAN','Threshold':pct,'ThresholdType':'PERCENTAGE'},'Subscribers':[{'SubscriptionType':'EMAIL','Address':args.email}]} for kind,pct in [('ACTUAL',50),('ACTUAL',80),('ACTUAL',100),('FORECASTED',100)]]
    c.create_budget(AccountId=args.account,Budget={'BudgetName':name,'BudgetLimit':{'Amount':str(args.amount),'Unit':'USD'},'TimeUnit':'MONTHLY','BudgetType':'COST'},NotificationsWithSubscribers=alerts)
    print('Created monthly budget alert. This is not a hard spending cap.')
if __name__=='__main__':main()
