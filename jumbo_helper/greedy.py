"""Ordered first-fit merging with bounded speculative parallel verification."""
import time


def build_greedy(initial, verifier, check_status, on_rejection=None, on_update=None):
    groups=[]
    stats={'attempted':0,'merged':0,'fast_rejected':0,'quick_calls':0,
           'quick_seconds':0.0,'completed_items':0,'stop_reason':'completed'}
    for item_number,item in enumerate(initial):
        merged=False;exhausted=False;index=0
        while index<len(groups) and not merged:
            batch=[]
            while index<len(groups) and len(batch)<verifier.workers:
                target=index;index+=1;candidate=groups[target]+item
                stats['attempted']+=1
                if candidate not in verifier.actual:
                    start=time.perf_counter();status=check_status(list(candidate))
                    stats['quick_seconds']+=time.perf_counter()-start;stats['quick_calls']+=1
                    if status!='pass':
                        stats['fast_rejected']+=1
                        if on_rejection:on_rejection(candidate,status)
                        continue
                    if not verifier.submit(candidate,predicted=True):
                        exhausted=True;break
                batch.append((target,candidate))
            # Resolve the whole batch before committing the earliest passing target.
            # Completion order never changes first-fit choice.
            while verifier.running:verifier.poll(block=True)
            for target,candidate in batch:
                if verifier.actual.get(candidate)=='pass':
                    groups[target]=candidate;merged=True;stats['merged']+=1;break
            if exhausted:break
        if not merged:groups.append(item)
        stats['completed_items']=item_number+1
        partition=tuple(groups)+initial[item_number+1:]
        if on_update:on_update(partition,dict(stats))
        if exhausted:
            stats['stop_reason']='compile_budget'
            return partition,stats
    return tuple(groups),stats
