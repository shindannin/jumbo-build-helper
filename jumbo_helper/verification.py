"""Bounded async compilation and durable counterexample collection."""
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import threading
import time

from .compiler import compile_group, compile_source
from .diagnostics import compile_codes
from .anneal import VerificationError


class AsyncVerifier:
    def __init__(self, compiler, workers, timeout, fast, failure_log=None, on_event=None, standalone=()):
        if workers<1:raise ValueError('workers must be positive')
        self.compiler=list(compiler);self.workers=workers;self.timeout=timeout
        self.standalone=frozenset(standalone)
        self.fast=fast;self.failure_log=Path(failure_log) if failure_log else None
        self.on_event=on_event
        self.pool=ThreadPoolExecutor(max_workers=workers)
        self.actual={};self.running={};self.checks=[];self.started=0
        self.failures=[];self.peak_active=0;self.active=0;self.lock=threading.Lock()
        self.phase_peak_active=0

    def _compile(self,group):
        with self.lock:
            self.active+=1;self.peak_active=max(self.peak_active,self.active)
            self.phase_peak_active=max(self.phase_peak_active,self.active)
        try:
            if self.on_event:self.on_event({'event':'compile_start','sources':[str(p) for p in group]})
            if len(group)==1 and group[0] in self.standalone:
                result=compile_source(group[0],self.compiler,self.timeout)
            else:
                result=compile_group(list(group),self.compiler,self.timeout)
            if self.on_event:self.on_event({'event':'compile_end','sources':[str(p) for p in group],**asdict(result)})
            return result
        finally:
            with self.lock:self.active-=1

    def submit(self,group,*,predicted=False):
        if group in self.actual or group in self.running:return False
        if len(self.running)>=self.workers:return False
        self.running[group]=(self.pool.submit(self._compile,group),predicted and getattr(self.fast,'is_approximate',True))
        self.started+=1
        return True

    def _counterexample(self,group,result):
        if hasattr(self.fast,'check_status'):
            prediction={'status':self.fast.check_status(list(group)), 'method':'indexed-heuristic-status'}
        else:
            prediction=asdict(self.fast.check(list(group)))
        checker=getattr(self.fast,'checker',None)
        profiles=getattr(checker,'profiles',{})
        inputs=[]
        for path in group:
            p=profiles.get(path)
            inputs.append({'path':str(path),'source':p.texts.get(path) if p else None,
                           'dependency_sha256':{str(k):v for k,v in p.fingerprints.items()} if p else {}})
        record={'schema':1,'recorded_at':datetime.now(timezone.utc).isoformat(),
                'sources':[str(p) for p in group], 'compiler':self.compiler,
                'analyzer':getattr(checker,'analyzer',None), 'prediction':prediction,
                'actual':asdict(result),'inputs':inputs,
                'jumbo_source':''.join(f'#include "{p.as_posix()}"\n' for p in group)}
        self.failures.append(record)
        # Controller is sole writer; persist immediately, not just at run end.
        if self.failure_log:
            self.failure_log.parent.mkdir(parents=True,exist_ok=True)
            with self.failure_log.open('a',encoding='utf-8') as output:
                output.write(json.dumps(record,ensure_ascii=False)+'\n');output.flush()

    def poll(self,block=False):
        if block and self.running:
            wait([f for f,p in self.running.values()],return_when=FIRST_COMPLETED)
        newly_failed=[]
        for group,(future,predicted) in list(self.running.items()):
            if not future.done():continue
            del self.running[group]
            result=future.result()
            check = {'sources':[str(p) for p in group], **asdict(result)}
            if result.status == 'fail':
                check['diagnostic_codes'] = compile_codes(result.diagnostics, len(group))
            self.checks.append(check)
            if result.status not in {'pass','fail'}:
                raise VerificationError(result.status+': '+', '.join(str(p) for p in group)+'\n'+result.diagnostics)
            self.actual[group]=result.status
            if result.status=='fail':
                newly_failed.append(group)
                if predicted:self._counterexample(group,result)
        return newly_failed

    def initial(self,groups):
        remaining=iter(groups);next_group=next(remaining,None)
        while next_group is not None or self.running:
            while next_group is not None and len(self.running)<self.workers:
                if not self.submit(next_group):raise VerificationError('could not submit initial verification')
                next_group=next(remaining,None)
            self.poll(block=True)
        if any(self.actual[g]!='pass' for g in groups):
            failed=[r for r in self.checks if r['status']!='pass']
            raise VerificationError('initial partition does not compile:\n'+'\n'.join(
                ', '.join(r['sources'])+'\n'+r['diagnostics'] for r in failed))

    def close(self):
        self.pool.shutdown(wait=True,cancel_futures=False)
