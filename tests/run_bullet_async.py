"""Repeat the pinned 97-file Bullet experiment with eight parallel workers."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import json
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from jumbo_helper import Checker,FastChecker
from jumbo_helper.async_anneal import optimize_async
from jumbo_helper.compiler import compile_group


def main():
    root=ROOT/'.tmp/external/bullet3';revision='2c204c49e56ed15ec5fcfa71d199ab6d6570b3f5'
    assert subprocess.check_output(['git','-C',str(root),'rev-parse','HEAD'],text=True).strip()==revision
    assert not subprocess.check_output(['git','-C',str(root),'status','--porcelain','--untracked-files=no'],text=True).strip()
    target=root/'src/BulletCollision'
    block=re.search(r'SET\(BulletCollision_SRCS\s+(.*?)\)',(target/'CMakeLists.txt').read_text(),re.S).group(1)
    names=list(dict.fromkeys(re.findall(r'[^\s()]+\.cpp\b',block)))
    paths=[target/name for name in names];assert len(paths)==97
    analyzer=['clang++','-std=c++17','--gcc-install-dir=/usr/lib/gcc/x86_64-linux-gnu/13','-O0','-I'+str(root/'src')]
    compiler=[*analyzer,'-c','{source}','-o','{object}']
    run_id=str(time.time_ns());failure_log=ROOT/f'out/false-passes/bullet-{run_id}.jsonl'
    failure_log.parent.mkdir(parents=True,exist_ok=True);failure_log.touch()
    report={'project':'BulletCollision','revision':revision,'sources':names,'analyzer':analyzer,'compiler':compiler,
            'workers':8,'analysis_workers':8,'profiles':[],'failure_log':str(failure_log)}
    out=ROOT/'out/bullet-async.json'
    def save():out.write_text(json.dumps(report,indent=2,ensure_ascii=False))
    total=time.perf_counter();checker=Checker(analyzer,120)
    def prepared(profile):
        report['profiles'].append({'source':str(profile.path.relative_to(target)),'seconds':profile.elapsed_seconds})
        print('prepared',len(report['profiles']),'/ 97',profile.path.name,flush=True);save()
    prep_start=time.perf_counter();checker.prepare(paths,workers=8,on_prepared=prepared)
    report['preparation_wall_seconds']=time.perf_counter()-prep_start
    report['preparation_worker_seconds']=sum(p['seconds'] for p in report['profiles'])
    fast=FastChecker(checker);report['index_seconds']=fast.index_seconds;save()
    print('analysis done',report['preparation_wall_seconds'],'start async search',flush=True)
    def improved(event):
        print('verified best',event,flush=True);report['latest_improvement']=event;save()
    result=optimize_async(paths,fast,compiler,seed=0,iterations=100000,seconds=90,max_compiles=500,
                           workers=8,compile_timeout=120,failure_log=failure_log,on_improvement=improved)
    report['result']=result;save()
    print('search done',result['best_group_count'],result['stats'],flush=True)
    recheck_start=time.perf_counter()
    with ThreadPoolExecutor(max_workers=8) as pool:
        report['final_recheck']=[asdict(r) for r in pool.map(lambda g:compile_group([Path(p) for p in g],compiler,120),result['best_groups'])]
    report['recheck_wall_seconds']=time.perf_counter()-recheck_start
    report['experiment_wall_seconds']=time.perf_counter()-total
    report['pair_evaluations']=fast.pair_evaluations
    save()
    assert all(r['status']=='pass' for r in report['final_recheck'])
    dest=ROOT/'out/bullet-async-best';dest.mkdir(exist_ok=True)
    for i,group in enumerate(result['best_groups']):
        (dest/f'jumbo_{i}.cpp').write_text(''.join(f'#include "{Path(p).as_posix()}"\n' for p in group))
    print(json.dumps({k:result[k] for k in ['best_group_count','compile_calls','peak_active_compiles','stats','baseline_seconds','search_seconds','drain_seconds','false_pass_count']},indent=2))


if __name__=='__main__':main()
