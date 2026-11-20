"""Sequential optimizer used to reproduce the original Bullet and Ninja experiments."""
from dataclasses import asdict
import math
from pathlib import Path
import random
import time

from jumbo_helper.anneal import neighbor, VerificationError
from jumbo_helper.compiler import compile_group


def optimize(paths, fast, compiler, *, seed=0, iterations=10000, seconds=60,
             start_temperature=1.442695, end_temperature=0.02,
             compile_timeout=120, on_improvement=None):
    paths=tuple(Path(p).resolve() for p in paths)
    if not paths or len(set(paths))!=len(paths):raise ValueError('distinct sources required')
    if iterations<1 or seconds<=0:raise ValueError('invalid search limits')
    if not 0<end_temperature<=start_temperature:raise ValueError('invalid temperature range')
    rng=random.Random(seed)
    started=time.perf_counter()
    actual={};quick={};checks=[];trajectory=[]
    stats={'attempted':0,'accepted':0,'accepted_worse':0,'accepted_equal':0,'fast_rejected':0,
           'compiler_rejected':0,'known_failure_rejected':0,'temperature_rejected':0,'no_op':0,'quick_calls':0}
    def verify(state):
        for group in state:
            if group not in actual:
                result=compile_group(list(group),compiler,compile_timeout)
                checks.append({'sources':[str(p) for p in group],**asdict(result)})
                if result.status not in {'pass','fail'}:
                    raise VerificationError(result.status+': '+result.diagnostics)
                actual[group]=result.status
            if actual[group]=='fail':return False
        return True
    current=tuple((p,) for p in paths)
    if verify(current) is not True:raise VerificationError('initial singleton partition does not compile')
    best=current
    trajectory.append({'iteration':0,'groups':len(best),'seconds':time.perf_counter()-started})
    # Baseline compilation is outside the SA wall-clock budget, but reported.
    baseline_seconds=time.perf_counter()-started
    search_start=time.perf_counter()
    reason='iterations'
    for iteration in range(1,iterations+1):
        if time.perf_counter()-search_start>=seconds:reason='time';break
        if len(best)==1:reason='one_group';break
        stats['attempted']+=1
        candidate,operation=neighbor(current,rng)
        if candidate is None:stats['no_op']+=1;continue
        delta=len(candidate)-len(current)
        progress=max((iteration-1)/iterations, min(1,(time.perf_counter()-search_start)/seconds))
        temperature=start_temperature*(end_temperature/start_temperature)**progress
        if delta>0 and rng.random()>=math.exp(-delta/temperature):
            stats['temperature_rejected']+=1;continue
        feasible=True
        for group in candidate:
            if actual.get(group)=='fail':
                stats['known_failure_rejected']+=1;feasible=False;break
            if actual.get(group)=='pass':continue
            if group not in quick:
                quick[group]=fast.check(list(group)).status
                stats['quick_calls']+=1
            if quick[group]!='pass':stats['fast_rejected']+=1;feasible=False;break
        if not feasible:continue
        if len(candidate)<len(best):
            verified=verify(candidate)
            if not verified:
                stats['compiler_rejected']+=1
                # Current state can also contain a group newly known to fail.
                if any(actual.get(group)=='fail' for group in current):current=best
                continue
            best=candidate
            event={'iteration':iteration,'groups':len(best),'operation':operation,'seconds':time.perf_counter()-started}
            trajectory.append(event)
            if on_improvement:on_improvement(event)
        current=candidate
        stats['accepted']+=1
        stats['accepted_worse']+=int(delta>0)
        stats['accepted_equal']+=int(delta==0)
    assert all(actual.get(group)=='pass' for group in best)
    assert sorted(p for group in best for p in group)==sorted(paths)
    return {'seed':seed,'objective':'group_count_only','best_group_count':len(best),
            'best_groups':[[str(p) for p in group] for group in best], 'verified':True,
            'trajectory':trajectory,'stats':stats,'stop_reason':reason,'baseline_seconds':baseline_seconds,
            'total_seconds':time.perf_counter()-started,'compile_calls':len(checks),
            'compile_seconds':sum(r['seconds'] for r in checks),'checks':checks,
            'settings':{'iterations':iterations,'seconds':seconds,'start_temperature':start_temperature,
                        'end_temperature':end_temperature}}
