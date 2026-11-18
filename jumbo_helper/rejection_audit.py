"""Opt-in, bounded real-compilation audit of heuristic rejections."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import time
import uuid

from .compiler import compile_group


class RejectionAudit:
    def __init__(self, limit, logfile):
        self.limit=limit
        self.logfile=Path(logfile)
        self.groups={}
        self.run_id=uuid.uuid4().hex

    def _write(self, record):
        self.logfile.parent.mkdir(parents=True,exist_ok=True)
        with self.logfile.open('a',encoding='utf-8') as output:
            output.write(json.dumps({'schema':1,'run_id':self.run_id,
                'recorded_at':datetime.now(timezone.utc).isoformat(),**record},ensure_ascii=False)+'\n')
            output.flush()

    def offer(self, group, status):
        if len(self.groups)>=self.limit:return
        group=tuple(group)
        if group in self.groups:return
        number=len(self.groups)+1
        self.groups[group]=(number,status)
        self._write({'event':'sampled','case_id':number,'sources':[str(p) for p in group],
                     'screen_status':status,'classification':'not_checked'})

    def run(self, fast, compiler, workers, timeout, progress):
        started=time.perf_counter()
        counts={'false_rejection':0,'confirmed_rejection':0,'inconclusive':0}
        progress.phase(f'rejection audit: {len(self.groups)} sampled groups (extra compiles)')
        progress.write('AUDIT: diagnostic compiles are separate from best-update verification and its budget')
        def compile_(group):
            progress.event({'event':'compile_start','sources':[str(p) for p in group],'purpose':'rejection audit'})
            result=compile_group(list(group),compiler,timeout)
            progress.event({'event':'compile_end','sources':[str(p) for p in group],
                            'purpose':'rejection audit',**asdict(result)})
            return result
        checker=getattr(fast,'checker',None)
        profiles=getattr(checker,'profiles',{})
        with ThreadPoolExecutor(max_workers=workers) as pool:
            jobs={pool.submit(compile_,group):group for group in self.groups}
            for job in as_completed(jobs):
                group=jobs[job];number,status=self.groups[group];actual=job.result()
                classification=('false_rejection' if actual.status=='pass' else
                                'confirmed_rejection' if actual.status=='fail' else 'inconclusive')
                counts[classification]+=1
                inputs=[]
                for path in group:
                    profile=profiles.get(path)
                    inputs.append({'path':str(path),
                        'source':profile.texts.get(path) if profile else path.read_text(encoding='utf-8',errors='replace'),
                        'dependency_sha256':{str(k):v for k,v in profile.fingerprints.items()} if profile else {}})
                self._write({'event':'checked','case_id':number,'sources':[str(p) for p in group],
                    'screen_status':status,'prediction':asdict(fast.check(list(group))),
                    'actual':asdict(actual),'classification':classification,'compiler':list(compiler),
                    'analyzer':getattr(checker,'analyzer',None),'working_directory':str(Path.cwd()),
                    'inputs':inputs,'jumbo_source':''.join(f'#include "{p.as_posix()}"\n' for p in group)})
                progress.write(f'AUDIT {classification.upper()} case={number}: '+', '.join(str(p) for p in group))
        summary={'sampled':len(self.groups),'compile_calls':sum(counts.values()),**counts,
                 'seconds':time.perf_counter()-started,'log_file':str(self.logfile),'run_id':self.run_id}
        progress.write('AUDIT SUMMARY '+json.dumps(summary))
        return summary
