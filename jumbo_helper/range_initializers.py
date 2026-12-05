"""Verified range initializers; no compiler monotonicity is assumed for safety."""
from collections import deque
import time


class RangeChecks:
    def __init__(self, initial, verifier, check_status, on_rejection, on_update, allow_unverified=False):
        self.initial=initial;self.verifier=verifier;self.check_status=check_status
        self.on_rejection=on_rejection;self.on_update=on_update
        self.allow_unverified=allow_unverified
        self.stats={'attempted':0,'merged':0,'fast_rejected':0,'quick_calls':0,'quick_seconds':0.0,
                    'processed_sources':0,'total_sources':sum(map(len,initial)),
                    'formed_groups':0,'peak_active_compiles':0,'stop_reason':'completed',
                    'cleanup_merges':0}
        with verifier.lock:verifier.phase_peak_active=0

    def group(self, start, end):
        return tuple(p for item in self.initial[start:end] for p in item)

    def batch(self, groups, on_complete=None):
        """Refill free worker slots immediately; retain input-order results."""
        groups=list(groups);answers=[None]*len(groups);pending={};cursor=0
        def completed(index, passed):
            answers[index]=passed
            if on_complete:on_complete(index,passed)
        while cursor<len(groups) or pending:
            while cursor<len(groups) and len(self.verifier.running)<self.verifier.workers:
                index=cursor;group=groups[index];cursor+=1
                self.stats['attempted']+=1
                status=self.verifier.actual.get(group)
                if status is not None:
                    completed(index,status=='pass');continue
                started=time.perf_counter();prediction=self.check_status(list(group))
                self.stats['quick_seconds']+=time.perf_counter()-started;self.stats['quick_calls']+=1
                if prediction!='pass':
                    self.stats['fast_rejected']+=1
                    if self.on_rejection:self.on_rejection(group,prediction)
                    completed(index,False);continue
                if group not in self.verifier.running:
                    if not self.verifier.submit(group,predicted=True):
                        raise RuntimeError('range verification queue is full')
                pending[index]=group
            if pending:
                self.verifier.poll(block=True)
                for index,group in list(pending.items()):
                    if group in self.verifier.actual:
                        del pending[index]
                        completed(index,self.verifier.actual[group]=='pass')
        return answers

    def publish(self, partition, processed, formed):
        self.stats['processed_sources']=processed;self.stats['formed_groups']=formed
        self.stats['merged']=len(self.initial)-len(partition)
        if self.on_update:self.on_update(tuple(partition),dict(self.stats))

    def finish(self, partition):
        with self.verifier.lock:self.stats['peak_active_compiles']=self.verifier.phase_peak_active
        verified=all(self.verifier.actual.get(g)=='pass' for g in partition)
        self.stats['verified']=verified
        if not verified:self.stats['stop_reason']='source_failed'
        if not self.allow_unverified:assert verified
        return tuple(partition),self.stats


def build_bisect(initial, verifier, check_status, on_rejection=None, on_update=None, on_phase=None):
    """Exponential probes then parallel interval refinement; can miss nonmonotone passes."""
    checks=RangeChecks(initial,verifier,check_status,on_rejection,on_update)
    groups=[];cursor=0;processed=0
    checks.publish(initial,0,0)
    while cursor<len(initial):
        remaining=len(initial)-cursor;low=1;high=remaining+1;length=2
        # Probe exponentially growing endpoints in batches. Prefer the longest
        # observed success even if an earlier probe failed.
        while low<remaining and length<=remaining:
            ends=[]
            for _ in range(verifier.workers):
                end=min(length,remaining);ends.append(end);length=end*2
                if end==remaining:break
            answers=checks.batch([checks.group(cursor,cursor+end) for end in ends])
            low=max([low]+[end for end,ok in zip(ends,answers) if ok is True])
            failures=[end for end,ok in zip(ends,answers) if ok is False and end>low]
            if failures:high=min(failures);break
            if ends[-1]==remaining:break
        while high-low>1 and low<remaining:
            points=sorted({low+(high-low)*i//(verifier.workers+1) for i in range(1,verifier.workers+1)})
            points=[p for p in points if low<p<high and p<=remaining]
            answers=checks.batch([checks.group(cursor,cursor+p) for p in points])
            low=max([low]+[p for p,ok in zip(points,answers) if ok is True])
            high=min([high]+[p for p,ok in zip(points,answers) if ok is False and p>low])
        group=checks.group(cursor,cursor+low);groups.append(group)
        cursor+=low;processed+=len(group)
        partition=tuple(groups)+initial[cursor:]
        checks.publish(partition,processed,len(groups))
    return checks.finish(groups)


def build_split(initial, verifier, check_status, on_rejection=None, on_update=None, on_phase=None, allow_unverified=False):
    """Breadth-first failing-range subdivision followed by adjacent merge sweeps."""
    checks=RangeChecks(initial,verifier,check_status,on_rejection,on_update,allow_unverified)
    count=min(verifier.workers,len(initial))
    pending=deque((i*len(initial)//count,(i+1)*len(initial)//count) for i in range(count))
    checks.stats['starting_groups']=count
    if on_phase:on_phase(f'split initialization: {len(initial)} items in {count} starting ranges, workers={verifier.workers}')
    accepted={}
    processed=0
    def partition():
        result=[];cursor=0
        while cursor<len(initial):
            if cursor in accepted:
                end, group = accepted[cursor]
            else:
                end, group = cursor + 1, initial[cursor]
            result.append(group)
            cursor=end
        return tuple(result)
    checks.publish(initial,0,0)
    while pending:
        ranges=[pending.popleft() for _ in range(min(verifier.workers,len(pending)))]
        batches=[checks.group(a,b) for a,b in ranges]
        answers=checks.batch(batches)
        for (a,b),group,ok in zip(ranges,batches,answers):
            if ok is True:
                accepted[a]=(b,group)
                processed+=len(group)
            elif ok is False:
                if b-a>1:
                    middle=(a+b)//2;pending.extend([(a,middle),(middle,b)])
        checks.publish(partition(),processed,len(accepted))
    groups=list(partition())
    if any(verifier.actual.get(g)!='pass' for g in groups):
        return checks.finish(groups)
    if on_phase:on_phase('split cleanup: verifying adjacent merges')
    # Alternating disjoint pairings cover every boundary. Repeat only if a merge
    # changed the partition; failed intervals need not be assumed monotone.
    round_number=0
    while len(groups)>1:
        round_number+=1
        changed=False
        for offset in (0,1):
            indices=list(range(offset,len(groups)-1,2));merge=set()
            checks.stats.update(cleanup_round=round_number,cleanup_pass=offset+1,
                                cleanup_done=0,cleanup_total=len(indices),cleanup_pass_merges=0)
            if on_phase:on_phase(f'split cleanup: round={round_number} pass={offset+1} pairs={len(indices)}')
            checks.publish(groups,checks.stats['total_sources'],len(groups))
            def pair_completed(index, passed):
                checks.stats['cleanup_done']+=1
                checks.stats['cleanup_checked']=checks.stats.get('cleanup_checked',0)+1
                if passed:
                    merge.add(indices[index])
                    checks.stats['cleanup_pass_merges']+=1
                checks.publish(groups,checks.stats['total_sources'],len(groups))
            checks.batch([groups[i]+groups[i+1] for i in indices],pair_completed)
            rebuilt=[];i=0
            while i<len(groups):
                if i in merge:rebuilt.append(groups[i]+groups[i+1]);i+=2
                else:rebuilt.append(groups[i]);i+=1
            groups=rebuilt;changed|=bool(merge);checks.stats['cleanup_merges']+=len(merge);checks.stats['cleanup_pass_merges']=0
            checks.publish(groups,checks.stats['total_sources'],len(groups))
        if not changed:break
    return checks.finish(groups)
