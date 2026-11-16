"""A first ~100-source scale experiment on the complete BulletCollision target."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import re
import statistics
import subprocess
import sys
import time
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from jumbo_helper import Checker,FastChecker
from jumbo_helper.compiler import compile_group
from jumbo_helper.anneal import optimize


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed',type=int,default=0)
    parser.add_argument('--seconds',type=float,default=90)
    parser.add_argument('--compiler',default='["clang++","-std=c++17","--gcc-install-dir=/usr/lib/gcc/x86_64-linux-gnu/13","-O0"]')
    args=parser.parse_args()
    root=ROOT/'.tmp/external/bullet3';revision='2c204c49e56ed15ec5fcfa71d199ab6d6570b3f5'
    assert subprocess.check_output(['git','-C',str(root),'rev-parse','HEAD'],text=True).strip()==revision
    assert not subprocess.check_output(['git','-C',str(root),'status','--porcelain','--untracked-files=no'],text=True).strip()
    target=root/'src/BulletCollision'
    block=re.search(r'SET\(BulletCollision_SRCS\s+(.*?)\)',(target/'CMakeLists.txt').read_text(),re.S).group(1)
    names=list(dict.fromkeys(re.findall(r'[^\s()]+\.cpp\b',block)))
    paths=[target/name for name in names]
    assert len(paths)==97
    analyzer=json.loads(args.compiler)+['-I'+str(root/'src')]
    compiler=[*analyzer,'-c','{source}','-o','{object}']
    report={'project':'BulletCollision','repository':'https://github.com/bulletphysics/bullet3','revision':revision,
            'sources':names,'analyzer':analyzer,'compiler':compiler,'seed':args.seed,'profiles':[]}
    out=ROOT/'out/bullet-anneal.json';out.parent.mkdir(exist_ok=True)
    def save():out.write_text(json.dumps(report,indent=2,ensure_ascii=False))
    started=time.perf_counter()
    control=compile_group(paths,compiler,120)
    report['all_in_one']=asdict(control);save()
    print('all in one',control.status,flush=True)
    checker=Checker(analyzer,120)
    for i,path in enumerate(paths):
        print('prepare',i+1,'/',len(paths),path.name,flush=True)
        checker.prepare([path]);p=checker.profiles[path.resolve()]
        report['profiles'].append({'source':names[i],'seconds':p.elapsed_seconds,'dependencies':len(p.fingerprints)})
        save()
    report['preparation_seconds']=sum(p['seconds'] for p in report['profiles'])
    fast=FastChecker(checker);report['index_seconds']=fast.index_seconds
    original=fast.check;timings=[];measurements={}
    def guarded(group):
        with patch('subprocess.run',side_effect=AssertionError('compiler invoked in heuristic')):
            result=original(group)
        timings.append(result.elapsed_seconds)
        measurements[tuple(str(p) for p in group)]={'seconds':result.elapsed_seconds,'prediction':result.status,'size':len(group)}
        return result
    fast.check=guarded
    def improved(event):
        print('improvement',event,flush=True)
        report['latest_improvement']=event;save()
    print('start annealing: verify initial 97 singleton groups, then search',flush=True)
    result=optimize(paths,fast,compiler,seed=args.seed,iterations=100000,seconds=args.seconds,
                    max_compiles=500,compile_timeout=120,on_improvement=improved)
    report['result']=result;save()
    print('search finished',result['best_group_count'],result['stats'],flush=True)
    report['final_recheck']=[]
    emit=ROOT/'out/bullet-best';emit.mkdir(exist_ok=True)
    for i,group in enumerate(result['best_groups']):
        src=emit/f'jumbo_{i}.cpp';src.write_text(''.join(f'#include "{Path(p).as_posix()}"\n' for p in group))
        check=compile_group([Path(p) for p in group],compiler,120)
        report['final_recheck'].append(asdict(check));save()
        print('recheck',i+1,'/',len(result['best_groups']),check.status,flush=True)
    matched=[]
    for check in result['checks']:
        measurement=measurements.get(tuple(check['sources']))
        if measurement:
            matched.append({**measurement,'compiler_seconds':check['seconds'],'actual':check['status']})
    report['quick_measurements']={'calls':len(timings),'total_seconds':sum(timings),
        'median_seconds':statistics.median(timings) if timings else 0,'max_seconds':max(timings,default=0),
        'pair_evaluations':fast.pair_evaluations,'compiled_subset':matched}
    report['total_experiment_seconds']=time.perf_counter()-started
    save()
    assert all(c['status']=='pass' for c in report['final_recheck'])
    print(json.dumps({'groups':result['best_group_count'],'preparation':report['preparation_seconds'],
        'index':report['index_seconds'],'calls':result['compile_calls'],'stop':result['stop_reason'],
        'quick':{k:v for k,v in report['quick_measurements'].items() if k!='compiled_subset'}},indent=2))


if __name__=='__main__':main()
