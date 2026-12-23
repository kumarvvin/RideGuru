# SPDX-License-Identifier: AGPL-3.0-only
"""Reproducible, local synthetic benchmark, not production load or traffic."""
import argparse
from datetime import datetime, timedelta, timezone
import itertools
import json
from pathlib import Path
import random
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.schedule_optimizer import Task, SchedulePolicy, solve_schedule
from backend.return_routing import Matrix

A,B="IAH","Downtown"
ROADS=Matrix("OSRM_LOCAL_MATRIX",{(A,B):(220,35),(B,A):(220,35)},"synthetic test matrix")
POLICY=SchedulePolicy(0,720,13,"SEDAN",4,(4,4,3,2))
HORIZON=720
COST=45
TIME=1000
WAIT=120
TURN=20


def fixtures(rng,count):
    # 10–13 offered rides over a work day; not 10–13 guaranteed completions.
    tasks=[]
    for i in range(count):
        start=(i//2)*95+rng.randrange(0,30)
        a,b=(A,B) if i%2==0 else (B,A)
        tasks.append(Task(str(i),a,b,start,start+rng.randrange(0,20),
                          35,220,rng.randrange(3000,10000),1,1,"SEDAN"))
    return sorted(tasks,key=lambda t:(t.earliest,t.latest,t.key))


def oracle(tasks,cap):
    """Independent exhaustive path validation for this two-zone fixture only."""
    best=None
    for count in range(min(len(tasks),cap)+1):
        for path in itertools.combinations(tasks,count):
            loc=A; end=0; earliest_end=0; empty=0; paid=0; pay=0
            for t in path:
                miles,travel=(0,0) if loc==t.origin else (220,35)
                if end+travel>t.earliest or t.latest-earliest_end-travel>WAIT:
                    break
                empty+=miles; paid+=t.paid_miles10; pay+=t.payout_cents
                end=t.latest+t.duration+TURN
                earliest_end=t.earliest+t.duration+TURN
                loc=t.destination
            else:
                if loc!=A:
                    empty+=220; end+=35
                if end>HORIZON:
                    continue
                value=pay-(COST*(paid+empty)+9)//10-(TIME*end+59)//60
                if best is None or (value,-count)>best:
                    best=(value,-count)
    return best[0]


def p95(values):
    return round(sorted(values)[max(0, (95*len(values)+99)//100-1)]*1000,3)


def run(cases,with_h3):
    rng=random.Random(149)
    h3=None
    if with_h3:
        from backend.h3_candidates import Observation, CandidateIndex
        now=datetime(2026,12,22,tzinfo=timezone.utc)
        observations=[Observation(str(i),"demo",29.4+rng.random(),-96+rng.random()*1.1,
                                  now,now+timedelta(minutes=5),True) for i in range(5000)]
        start=perf_counter(); h3=CandidateIndex(observations,scope="demo",now=now,enabled=True)
        build=perf_counter()-start
    elapsed=[]; h3_times=[]; linear_times=[]; combined=[]; improved=0; gains=[]; fallback=0
    for i in range(cases):
        tasks=fixtures(rng,10+i%4)
        if h3:
            query=dict(scope="demo",lat=29.5+rng.random()*.7,lon=-95.8+rng.random()*.7,
                       radius_m=2500,now=now,authorize=lambda k:int(k)%7!=0)
            start=perf_counter(); indexed=h3.query(**query); indexed_time=perf_counter()-start
            start=perf_counter(); linear=h3.query(**query,baseline=True); linear_time=perf_counter()-start
            assert indexed.source=="H3", indexed.source
            assert indexed.drivers==linear.drivers
            assert indexed.drivers, "fixture needs a shortlisted driver"
            h3_times.append(indexed_time); linear_times.append(linear_time)
            # Both paths chose the same synthetic driver snapshot; derive that
            # driver's repeatable synthetic offers, not unrelated solver input.
            tasks=fixtures(random.Random(149+int(indexed.drivers[0])*1000+i),10+i%4)
        exact=oracle(tasks,13); baseline=oracle(tasks,1)
        start=perf_counter()
        result=solve_schedule(tasks=tasks,policy=POLICY,origin=A,destination=A,
                              horizon=HORIZON,max_wait=WAIT,cost_rate=COST,time_rate=TIME,matrix=ROADS)
        duration=perf_counter()-start
        elapsed.append(duration)
        if h3: combined.append(indexed_time+duration)
        if result["status"]!="OPTIMAL":
            fallback+=1
            continue
        assert result["projected_value_cents"]==exact, (result,exact)
        assert exact>=baseline
        improvement=exact-baseline
        gains.append(improvement)
        improved+=improvement>0
    out=dict(synthetic=True,cases=cases,offered_rides_per_case="10–13",exact_matches=cases-fallback,
             solver_fallbacks=fallback,strictly_better_vs_one_ride=improved,
             median_incremental_value_cents=sorted(gains)[len(gains)//2] if gains else None,
             solver_p95_ms=p95(elapsed))
    if h3:
        out.update(drivers=5000,h3_exact_query_matches=cases,h3_index_build_ms=round(build*1000,3),
                   h3_query_p95_ms=p95(h3_times),linear_query_p95_ms=p95(linear_times),
                   combined_query_and_one_solver_p95_ms=p95(combined))
    print(json.dumps(out,indent=2))
    if fallback: raise SystemExit("One or more solver cases fell back; inspect run before claiming full validation.")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cases",type=int,default=100)
    p.add_argument("--with-h3",action="store_true",help="Requires H3 adapter from #152")
    args=p.parse_args()
    if not 1<=args.cases<=1000: p.error("cases must be 1..1000")
    run(args.cases,args.with_h3)
