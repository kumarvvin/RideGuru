# SPDX-License-Identifier: AGPL-3.0-only
"""Offline, synthetic one-to-one optimization benchmark. Never changes marketplace state.

Inputs are prevalidated opportunities expressed as positive, integer-cent incremental
values. The solver cannot determine eligibility or set fares. No actual ride identifiers
or passenger/driver data should be provided to this benchmark.
"""
from functools import lru_cache

MAX_ACTORS = 12

def _prepare(edges):
    if not isinstance(edges,list) or len(edges)>MAX_ACTORS**2:raise ValueError("Invalid benchmark edge count")
    seen={}
    for row in edges:
        if not isinstance(row,dict) or set(row)!={"driver","return","incremental_value_cents"}:
            raise ValueError("Invalid opportunity")
        d,r,v=row["driver"],row["return"],row["incremental_value_cents"]
        if any(not isinstance(x,str) or not 1<=len(x)<=64 for x in (d,r)) or type(v) is not int or not 0<v<=1_000_000:
            raise ValueError("Invalid opportunity value")
        if (d,r) in seen:raise ValueError("Duplicate opportunity")
        seen[(d,r)]=v
    drivers=sorted({d for d,_ in seen});rides=sorted({r for _,r in seen})
    if len(drivers)>MAX_ACTORS or len(rides)>MAX_ACTORS:raise ValueError("Benchmark capacity exceeded")
    return seen,drivers,rides

def _result(seen,chosen,solver):
    if len({d for d,_ in chosen})!=len(chosen) or len({r for _,r in chosen})!=len(chosen):
        raise RuntimeError("Solver produced conflicting opportunities")
    return {"solver":solver,"synthetic":True,"bookable":False,
            "total_incremental_value_cents":sum(seen[k] for k in chosen),
            "opportunities":[{"driver":d,"return":r,"incremental_value_cents":seen[d,r]} for d,r in sorted(chosen)]}

def optimize(edges,engine="auto"):
    seen,drivers,rides=_prepare(edges)
    if engine not in ("auto","python","ortools"):raise ValueError("Unknown benchmark solver")
    if engine!="python":
        try:
            from ortools.sat.python import cp_model
        except ImportError:
            if engine=="ortools":raise RuntimeError("Optional OR-Tools not installed")
        else:
            model=cp_model.CpModel()
            choices={k:model.new_bool_var("edge_"+str(i)) for i,k in enumerate(sorted(seen))}
            for d in drivers:model.add(sum(x for (a,b),x in choices.items() if a==d)<=1)
            for r in rides:model.add(sum(x for (a,b),x in choices.items() if b==r)<=1)
            model.maximize(sum(seen[k]*x for k,x in choices.items()))
            solver=cp_model.CpSolver();solver.parameters.num_search_workers=1;solver.parameters.max_time_in_seconds=2
            status=solver.solve(model)
            if status==cp_model.OPTIMAL:
                return _result(seen,[k for k,x in choices.items() if solver.value(x)],"ORTOOLS_CP_SAT")
            if engine=="ortools":raise RuntimeError("OR-Tools did not prove an optimal solution")
    # Standard-library exact, bounded DP; at most 12 * 2^12 states.
    @lru_cache(None)
    def best(i,mask):
        if i==len(drivers):return 0,()
        score,pairs=best(i+1,mask)
        d=drivers[i]
        for j,r in enumerate(rides):
            if mask&(1<<j) or (d,r) not in seen:continue
            value,tail=best(i+1,mask|(1<<j))
            option=(value+seen[d,r],((d,r),)+tail)
            if option[0]>score or (option[0]==score and option[1]<pairs):score,pairs=option
        return score,pairs
    _,chosen=best(0,0)
    return _result(seen,chosen,"PYTHON_EXACT")
