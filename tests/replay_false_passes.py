"""Replay recorded false passes with shared preparation and bounded compilation."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import gzip
import json
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from jumbo_helper import Checker,FastChecker
from jumbo_helper.compiler import compile_group
from jumbo_helper.profile_cache import ProfileCache


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('log',type=Path)
    parser.add_argument('--output',type=Path,default=ROOT/'out/false-pass-replay.json')
    parser.add_argument('--analysis-jobs',type=int,default=8)
    parser.add_argument('--jobs',type=int,default=8)
    parser.add_argument('--profile-cache',type=Path,default=Path('/tmp/jbh-replay-profiles'))
    parser.add_argument('--positive-report',type=Path,help='also recheck the verified best groups in an experiment report')
    args=parser.parse_args()
    records=[];hashes={};sources=defaultdict(set);results=[]
    opener=gzip.open if args.log.suffix=='.gz' else open
    for line in opener(args.log,'rt'):
        item=json.loads(line);changed=set()
        for source in item['inputs']:
            for name,expected in source['dependency_sha256'].items():
                if name not in hashes:
                    path=Path(name)
                    hashes[name]=hashlib.sha256(path.read_text(encoding='utf-8',errors='replace').encode()).hexdigest() if path.exists() else None
                if hashes[name]!=expected:changed.add(name)
        if changed:
            results.append({'sources':item['sources'],'status':'input_changed','files':sorted(changed)})
            continue
        record={key:item[key] for key in ['sources','compiler','analyzer']}
        records.append(record)
        sources[tuple(record['analyzer'])].update(Path(p) for p in record['sources'])
    if args.positive_report:
        positive=json.loads(args.positive_report.read_text())
        assert positive['result']['verified']
        for group in positive['result']['best_groups']:
            record={'sources':group,'analyzer':positive['analyzer'],'compiler':positive['compiler'],'positive':True}
            records.append(record)
            sources[tuple(record['analyzer'])].update(Path(p) for p in group)
    sessions={}
    for command,paths in sources.items():
        print('prepare replay inputs',len(paths),flush=True)
        checker=Checker(list(command));cache=ProfileCache(args.profile_cache,command)
        cache.hashes=hashes
        for path in paths:
            profile=cache.load(path)
            if profile:checker.profiles[path]=profile
        checker.prepare(sorted(paths),workers=args.analysis_jobs,on_prepared=cache.save)
        sessions[command]=FastChecker(checker)
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        jobs={}
        for record in records:
            paths=[Path(p) for p in record['sources']]
            started=time.perf_counter()
            predicted=sessions[tuple(record['analyzer'])].check_status(paths)
            quick_seconds=time.perf_counter()-started
            jobs[pool.submit(compile_group,paths,record['compiler'],180)]=(record,predicted,quick_seconds)
        for job in as_completed(jobs):
            record,predicted,quick_seconds=jobs[job];actual=job.result()
            if actual.status not in {'pass','fail'}:status='compiler_error'
            elif record.get('positive'):
                status='positive_match' if predicted==actual.status=='pass' else 'false_rejection' if actual.status=='pass' else 'not_reproduced'
            elif predicted==actual.status=='fail':status='fixed'
            elif predicted=='pass' and actual.status=='fail':status='still_missed'
            else:status='not_reproduced'
            results.append({'sources':record['sources'],'status':status,'predicted':predicted,
                            'actual':actual.status,'diagnostics':actual.diagnostics,
                            'quick_seconds':quick_seconds,'compile_seconds':actual.seconds})
            print('replayed',len(results),status,flush=True)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(results,indent=2,ensure_ascii=False))
    statuses=['fixed','still_missed','input_changed','not_reproduced','compiler_error','positive_match','false_rejection']
    print(json.dumps({'total':len(results),**{key:sum(r['status']==key for r in results) for key in statuses}},indent=2))
    return int(any(r['status'] not in {'fixed','positive_match'} for r in results))


if __name__=='__main__':
    import multiprocessing
    multiprocessing.set_start_method('spawn')
    raise SystemExit(main())
