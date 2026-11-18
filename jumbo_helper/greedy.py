"""Contiguous greedy merging with ordered, bounded speculative lookahead."""
import time


def build_greedy(initial, verifier, check_status, on_rejection=None, on_update=None):
    closed=[]
    current=initial[0]
    cursor=1
    stats={'attempted':0,'merged':0,'fast_rejected':0,'quick_calls':0,
           'quick_seconds':0.0,'completed_items':1,'processed_sources':len(current),
           'total_sources':sum(map(len,initial)),'formed_groups':1,
           'discarded_candidates':0,'peak_active_compiles':0,'stop_reason':'completed'}
    with verifier.lock:verifier.phase_peak_active=0

    def publish():
        stats['completed_items']=cursor
        stats['formed_groups']=len(closed)+1
        partition=tuple(closed)+(current,)+initial[cursor:]
        if on_update:on_update(partition,dict(stats))
        return partition

    publish()
    while cursor<len(initial):
        prefix=current;batch=[];exhausted=False
        # Check consecutive extensions concurrently, but commit strictly in order.
        for end in range(cursor,min(len(initial),cursor+verifier.workers)):
            prefix=prefix+initial[end]
            stats['attempted']+=1
            status=verifier.actual.get(prefix)
            if status is None:
                start=time.perf_counter();prediction=check_status(list(prefix))
                stats['quick_seconds']+=time.perf_counter()-start;stats['quick_calls']+=1
                if prediction!='pass':
                    stats['fast_rejected']+=1
                    if on_rejection:on_rejection(prefix,prediction)
                    batch.append((prefix,False));break
                if not verifier.submit(prefix,predicted=True):
                    exhausted=True;break
            batch.append((prefix,True))
            if status=='fail':break
        for offset,(candidate,compiled) in enumerate(batch):
            while compiled and candidate not in verifier.actual:
                verifier.poll(block=True)
            added=initial[cursor]
            if compiled and verifier.actual.get(candidate)=='pass':
                current=candidate;stats['merged']+=1
                cursor+=1;stats['processed_sources']+=len(added)
                publish()
            else:
                # Cut at the first failed extension, even if a longer speculative
                # extension happened to pass. Never return to a closed group.
                closed.append(current);current=added
                cursor+=1;stats['processed_sources']+=len(added)
                stats['discarded_candidates']+=len(batch)-offset-1
                publish()
                break
        # Already-started speculative jobs still finish, but cannot change the cut.
        while verifier.running:verifier.poll(block=True)
        if exhausted:
            stats['stop_reason']='compile_budget'
            break
    with verifier.lock:stats['peak_active_compiles']=verifier.phase_peak_active
    return publish(),stats
