"""Count-only SA with a coalesced, bounded asynchronous best verifier."""
import math
from pathlib import Path
import random
import time
from .anneal import neighbor
from .verification import AsyncVerifier
from .resume import validate_partition
from .greedy import build_greedy
from .range_initializers import build_bisect, build_split
from .initial_checks import use_initial_checks


def split_failed_groups(state, actual):
    """Repair a provisional state locally; the result still needs verification."""
    return tuple(part for group in state for part in
        (tuple((path,) for path in group) if actual.get(group)=='fail' else (group,)))


def optimize_async(paths,fast,compiler,*,seed=0,iterations=100000,seconds=90,
                   start_temperature=1.442695,end_temperature=0.02,
                   compile_timeout=120,workers=8,failure_log=None,on_improvement=None,on_event=None,on_phase=None,on_progress=None,initial_groups=None,on_rejection=None,initializer='single',anneal=True,initial_check='auto',standalone=(),
                   link_screen=None, verify_link=None):
    paths=tuple(Path(p).resolve() for p in paths)
    if not paths or len(set(paths))!=len(paths):raise ValueError('distinct sources required')
    initial=validate_partition(initial_groups,paths) if initial_groups is not None else tuple((p,) for p in paths)
    pinned=frozenset(Path(p).resolve() for p in standalone)
    if not pinned.issubset(paths):
        raise ValueError('standalone sources must belong to the partition')
    if pinned and initial_groups is not None:
        adjusted=[]
        for group in initial:
            remaining=tuple(p for p in group if p not in pinned)
            if remaining:
                adjusted.append(remaining)
            adjusted.extend((p,) for p in group if p in pinned)
        initial=tuple(adjusted)
    precheck=use_initial_checks(initial_check,initializer,getattr(fast,'is_approximate',True) is False,initial_groups is not None)
    if workers<1 or iterations<1 or seconds<=0:raise ValueError('invalid search limits')
    if not 0<end_temperature<=start_temperature:raise ValueError('invalid temperatures')
    if initializer not in {'single','greedy','bisect','split'}:raise ValueError('invalid initializer')
    started=time.perf_counter();rng=random.Random(seed)
    verifier=AsyncVerifier(compiler,workers,compile_timeout,fast,failure_log,on_event,standalone=pinned)
    best=initial;current=best;pending=None;quick={};history=[]
    events=[];stats={'attempted':0,'accepted':0,'accepted_worse':0,'accepted_equal':0,
        'fast_rejected':0,'known_failure_rejected':0,'compiler_failed_groups':0,
        'temperature_rejected':0,'no_op':0,'quick_calls':0,'offers':0,'superseded':0,
        'iterations_while_compiling':0}
    quick_seconds=0.0
    check_status=getattr(fast, 'check_status', lambda group: fast.check(group).status)
    if pinned:
        predict=check_status
        def check_status(group):
            if len(group)>1 and not pinned.isdisjoint(group):
                return 'fixed_standalone'
            return 'pass' if len(group)==1 and group[0] in pinned else predict(group)
        audit_rejection=on_rejection
        def on_rejection(group,status):
            if audit_rejection and status!='fixed_standalone':
                audit_rejection(group,status)
    iteration=0
    processed_checks=0
    operations={name:0 for name in ['move','swap','merge','split','reorder']}
    temperature=start_temperature
    next_report=0.0
    best_limit = len(initial)
    failed_links = set()

    def screened(state):
        return state not in failed_links and (link_screen is None or link_screen.allows(state, verifier.actual))

    def link_passes(state):
        if not screened(state):
            return False
        if verify_link and not verify_link(state):
            failed_links.add(state)
            return False
        return True

    def report(force=False):
        nonlocal next_report
        if on_progress is None:return
        now=time.perf_counter()
        if force or now>=next_report:
            on_progress({'initial_groups':len(initial),'current_groups':len(current),
                         'best_groups':len(best) if best_limit != math.inf and all(verifier.actual.get(g)=='pass' for g in best) else None,'attempted':stats['attempted'],
                         'accepted':stats['accepted'],'temperature':temperature,
                         'iteration_limit':iterations,'search_limit_seconds':seconds,
                         'search_elapsed_seconds':now-search_start})
            next_report=now+1.0
    def settle():
        nonlocal pending,best,current,history,processed_checks,best_limit
        failed=verifier.poll()
        stats['compiler_failed_groups']+=len(failed)
        # A failed candidate is invalid, but its independently verified groups
        # remain useful. Construct a different, fully verified partition by
        # expanding every other group back to the verified singleton baseline.
        repaired=[]
        if len(verifier.checks)!=processed_checks:
            processed_checks=len(verifier.checks)
            for state,offered_at in history:
                partition=tuple(part for group in state for part in
                    ((group,) if verifier.actual.get(group)=='pass' else tuple((p,) for p in group)))
                # On resume, singleton groups are not necessarily verified.
                # Never promote a repaired partition merely because its parent was valid.
                if len(partition)<best_limit and all(verifier.actual.get(g)=='pass' for g in partition):
                    repaired.append((partition,offered_at))
        # Superseding a pending candidate must not discard a completed valid
        # improvement. Retain a bounded set of early and small candidates.
        history=[h for h in history if len(h[0])<best_limit and h[0] not in failed_links and not any(verifier.actual.get(g)=='fail' for g in h[0])]
        completed=repaired+[h for h in history if all(verifier.actual.get(g)=='pass' for g in h[0])]
        for state, offered_at in sorted(completed, key=lambda h: len(h[0])):
            if not link_passes(state):
                continue
            best = state
            best_limit = len(best)
            event={'iteration':iteration,'offered_iteration':offered_at,'groups':len(best),'seconds':time.perf_counter()-started}
            events.append(event)
            if on_improvement:on_improvement(event)
            break
        history=[h for h in history if len(h[0])<best_limit and h[0] not in failed_links]
        if any(verifier.actual.get(g)=='fail' for g in current):
            # Preserve the other provisional groups rather than restarting
            # their search whenever one group fails real compilation.
            current=split_failed_groups(current,verifier.actual)
        if pending and (len(pending[0])>=best_limit or pending[0] in failed_links or any(verifier.actual.get(g)=='fail' for g in pending[0])):
            pending=None
        if pending is None and history:
            # If the smallest candidate fails, resume a retained prospective
            # improvement instead of abandoning all partially verified work.
            pending=min(history,key=lambda h:len(h[0]))
        if pending:
            # Dispatch only from the smallest pending candidate. Older jobs
            # already running finish/cache; no unbounded executor task queue.
            for g in pending[0]:
                if len(verifier.running)>=workers:break
                verifier.submit(g,predicted=True)
    try:
        if precheck:
            if on_phase:on_phase(f'initial verification: {len(initial)} groups, {len(paths)} sources, {workers} workers')
            verifier.initial(best)
        elif on_phase:on_phase('initial verification skipped: split starts with parallel source ranges')
        baseline_seconds=time.perf_counter()-started if precheck else 0.0
        initial_compile_calls=len(verifier.checks)
        events.append({'iteration':0,'groups':len(best),'seconds':baseline_seconds,'verified':precheck})
        init_stats=None;init_seconds=0.0
        if initializer!='single':
            if on_phase:on_phase(f'{initializer} initialization: {len(paths)} sources, workers={workers}')
            init_started=time.perf_counter()
            def init_update(partition,detail):
                nonlocal best,current
                if (len(partition)<len(best) or not all(verifier.actual.get(g)=='pass' for g in best)) and all(verifier.actual.get(g)=='pass' for g in partition):
                    best=partition
                    event={'iteration':0,'phase':initializer,'groups':len(best),'seconds':time.perf_counter()-started}
                    events.append(event)
                    if on_improvement:on_improvement(event)
                current=partition
                if on_progress:on_progress({'initial_groups':len(initial),'current_groups':len(current),
                    'best_groups':len(best) if all(verifier.actual.get(g)=='pass' for g in best) else None,'attempted':0,'accepted':0,'temperature':start_temperature,
                    'greedy_done':detail['processed_sources'],'greedy_total':detail['total_sources'],
                    'greedy_groups':detail['formed_groups'],
                    **{k:v for k,v in detail.items() if k.startswith('cleanup_')}})
            builder={'greedy':build_greedy,'bisect':build_bisect,'split':build_split}[initializer]
            extra={'on_phase':on_phase} if initializer!='greedy' else {}
            if initializer=='split':extra['allow_unverified']=not precheck
            best,init_stats=builder(initial,verifier,check_status,on_rejection,init_update,**extra)
            init_stats['compile_calls']=len(verifier.checks)-initial_compile_calls
            current=best;init_seconds=time.perf_counter()-init_started
        anneal_initial_count=len(best)
        complete=all(verifier.actual.get(g)=='pass' for g in best)
        requested_anneal=anneal
        anneal=anneal and complete
        reason=('initialization_'+init_stats['stop_reason'] if not complete else 'iterations' if anneal else 'annealing_disabled')
        if anneal and on_phase:on_phase(f'annealing: initial best={len(best)} groups')
        best_limit = len(best)
        reorder_trials = iter(())
        if anneal and not link_passes(best):
            # Keep the compile-valid initializer for the existing post-repair
            # fallback, but let equal-size and larger clean alternatives compete.
            best_limit = math.inf
            if link_screen is not None:
                reorder_trials = link_screen.reorder_trials(best)
        search_start=time.perf_counter()
        report(True)
        for iteration in range(1,iterations+1) if anneal else ():
            settle()
            report()
            if best_limit==1:reason='one_group';break
            if time.perf_counter()-search_start>=seconds:reason='time';break
            stats['attempted']+=1
            stats['iterations_while_compiling']+=bool(verifier.running)
            candidate = next(reorder_trials, None)
            if candidate is None:
                candidate,operation=neighbor(current,rng)
            else:
                operation = 'reorder'
            operations[operation]+=1
            if candidate is None:stats['no_op']+=1;continue
            delta=len(candidate)-len(current)
            progress=max((iteration-1)/iterations,min(1,(time.perf_counter()-search_start)/seconds))
            temperature=start_temperature*(end_temperature/start_temperature)**progress
            if delta>0 and rng.random()>=math.exp(-delta/temperature):stats['temperature_rejected']+=1;continue
            feasible=True
            for g in candidate:
                if verifier.actual.get(g)=='fail':stats['known_failure_rejected']+=1;feasible=False;break
                if verifier.actual.get(g)=='pass':continue
                if g not in quick:
                    ts=time.perf_counter();quick[g]=check_status(list(g))
                    quick_seconds+=time.perf_counter()-ts;stats['quick_calls']+=1
                if quick[g]!='pass':
                    stats['fast_rejected']+=1;feasible=False
                    if on_rejection:on_rejection(g,quick[g])
                    break
            if not feasible or not screened(candidate):continue
            current=candidate;stats['accepted']+=1
            stats['accepted_worse']+=int(delta>0);stats['accepted_equal']+=int(delta==0)
            # Never compile just because the current state improved. Offer only
            # prospective verified-best updates, preferring smaller queued ones.
            if len(candidate)<best_limit and (pending is None or len(candidate)<len(pending[0])):
                stats['offers']+=1
                if pending:stats['superseded']+=1
                pending=(candidate,iteration)
                history.append(pending)
                if len(history)>32:
                    history=history[:8]+sorted(history[8:],key=lambda h:len(h[0]))[:24]
        search_seconds=time.perf_counter()-search_start if anneal else 0.0
        report(True)
        # Keep at most the one best pending candidate; finish verification after
        # search budget. Per-process timeout still applies.
        drain_start=time.perf_counter()
        if on_phase and (pending or verifier.running):on_phase('waiting for candidate verification')
        while pending or verifier.running:
            settle()
            report(True)
            if not verifier.running:break
            verifier.poll(block=True)
        settle()
        report(True)
        drain_seconds=time.perf_counter()-drain_start
        stats['compiler_failed_groups']=sum(r['status']=='fail' for r in verifier.checks)
        complete=all(verifier.actual.get(g)=='pass' for g in best)
        if link_screen is not None:
            stats['link_screen'] = dict(checks=link_screen.checks, rejected=link_screen.rejections,
                                        build_rejections=link_screen.build_rejections, seconds=link_screen.seconds, group_scans=link_screen.symbols.cache_info().misses,
                                        final_build_failures=len(failed_links))
        stats['operations']=operations
        return {'seed':seed,'objective':'group_count_only','best_group_count':len(best) if complete else None,
            'initial_compile_calls':initial_compile_calls,'initial_check_performed':precheck,'annealing_executed':anneal,
            'partial_groups':[[str(p) for p in g] for g in best if verifier.actual.get(g)=='pass'] if not complete else [],
            'unverified_groups':[[str(p) for p in g] for g in best if g not in verifier.actual],
            'failed_groups':[[str(p) for p in g] for g in best if verifier.actual.get(g)=='fail'],
            'initial_group_count':len(initial),'source_count':len(paths),'final_current_group_count':len(current),
            'anneal_initial_group_count':anneal_initial_count,
            'initialization':init_stats,'initialization_seconds':init_seconds,
            'greedy':init_stats if initializer=='greedy' else None,'greedy_seconds':init_seconds if initializer=='greedy' else 0.0,
            'best_groups':[[str(p) for p in g] for g in best] if complete else [],'verified':complete,'trajectory':events,
            'stats':stats,'stop_reason':reason,'baseline_seconds':baseline_seconds,'search_seconds':search_seconds,
            'drain_seconds':drain_seconds,'total_seconds':time.perf_counter()-started,
            'compile_calls':len(verifier.checks),'compile_seconds':sum(r['seconds'] for r in verifier.checks),
            'peak_active_compiles':verifier.peak_active,'quick_seconds':quick_seconds,
            'checks':verifier.checks,'false_pass_count':len(verifier.failures),
            'failure_log':str(failure_log) if failure_log else None,
            'settings':{'workers':workers,'iterations':iterations,'seconds':seconds,
                        'initializer':initializer,'anneal':requested_anneal,'initial_check':initial_check,
                        'start_temperature':start_temperature,'end_temperature':end_temperature}}
    finally:verifier.close()
