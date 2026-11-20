"""Run actual SA on unchanged pinned Ninja sources containing real collisions."""
from dataclasses import asdict
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from jumbo_helper import Checker, FastChecker
from jumbo_helper.compiler import compile_group,compile_source
from tests.legacy_anneal import optimize

root=ROOT/'.tmp/external/ninja'
revision='2daa09ba270b0a43e1929d29b073348aa985dfaa'
assert subprocess.check_output(['git','-C',str(root),'rev-parse','HEAD'],text=True).strip()==revision
assert not subprocess.check_output(['git','-C',str(root),'status','--porcelain','--untracked-files=no'],text=True).strip()
names=['build_log.cc','deps_log.cc','disk_interface.cc','eval_env.cc','graph.cc','state.cc','util.cc','string_piece_util.cc']
paths=[root/'src'/name for name in names]
analyzer=['clang++','-std=c++17','--gcc-install-dir=/usr/lib/gcc/x86_64-linux-gnu/13','-O0','-I'+str(root/'src')]
compiler=[*analyzer,'-c','{source}','-o','{object}']
report={'project':'Ninja','repository':'https://github.com/ninja-build/ninja','revision':revision,
        'sources':names,'analyzer':analyzer,'compiler':compiler,'baseline':[],'controls':[],'runs':[]}
out=ROOT/'out/ninja-anneal.json';out.parent.mkdir(exist_ok=True)
def save():out.write_text(json.dumps(report,indent=2,ensure_ascii=False))
for path in paths:
 print('baseline',path.name,flush=True)
 result=compile_source(path,compiler)
 report['baseline'].append({'source':path.name,**asdict(result)});save()
 if result.status!='pass':raise RuntimeError(result.diagnostics)
for group in [paths[:2],paths]:
 result=compile_group(group,compiler)
 report['controls'].append({'sources':[p.name for p in group],**asdict(result)})
 print('control',len(group),result.status,flush=True);save()
checker=Checker(analyzer)
for path in paths:
 print('prepare',path.name,flush=True);checker.prepare([path])
report['preparation_seconds']=sum(p.elapsed_seconds for p in checker.profiles.values())
for seed in [0,1,2]:
 fast=FastChecker(checker)
 # Runtime guard on the heuristic itself. Actual compilation is deliberately
 # performed only by optimize's verifier, outside this guarded call.
 original=fast.check
 def guarded(group):
  with patch('subprocess.run',side_effect=AssertionError('compiler in heuristic')):
   return original(group)
 fast.check=guarded
 print('anneal seed',seed,flush=True)
 result=optimize(paths,fast,compiler,seed=seed,iterations=20000,seconds=30,
                 on_improvement=lambda event:print('improved',event,flush=True))
 # Fresh compilation of exported best groups, independent of verifier cache.
 result['final_recheck']=[asdict(compile_group([Path(p) for p in group],compiler)) for group in result['best_groups']]
 assert all(r['status']=='pass' for r in result['final_recheck'])
 result['index_seconds']=fast.index_seconds
 report['runs'].append(result);save()
 print('done',seed,result['best_group_count'],result['stats'],flush=True)
