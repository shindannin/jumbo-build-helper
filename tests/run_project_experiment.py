"""Compile, link and smoke-test complete yaml-cpp partitions at a pinned revision."""
from __future__ import annotations
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import random
import subprocess
import sys
import time
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from jumbo_helper import Checker, FastChecker

SMOKE=r'''#include <yaml-cpp/yaml.h>
#include <iostream>
int main() {
  auto doc=YAML::Load("name: jumbo\nvalues: [2, 3, 5]\n");
  if(doc["name"].as<std::string>()!="jumbo" || doc["values"][2].as<int>()!=5) return 1;
  YAML::Emitter out; out << doc;
  auto again=YAML::Load(out.c_str());
  if(again["values"].size()!=3) return 2;
  try { YAML::Load("[unterminated"); return 3; } catch(const YAML::ParserException&) {}
  std::cout << "parse / emit / reload / error handling OK\n";
}
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compiler',default='["clang++","-std=c++17","--gcc-install-dir=/usr/lib/gcc/x86_64-linux-gnu/13"]',help='JSON command prefix used for both analysis and compilation; requires Clang')
    parser.add_argument('--work',type=Path,default=ROOT/'out/project-experiment')
    args=parser.parse_args()
    root=ROOT/'.tmp/external/yaml-cpp'
    pinned='f7320141120f720aecc4c32be25586e7da9eb978'
    assert subprocess.check_output(['git','-C',str(root),'rev-parse','HEAD'],text=True).strip()==pinned
    assert not subprocess.check_output(['git','-C',str(root),'status','--porcelain','--untracked-files=no'],text=True).strip()
    paths=sorted(root.glob('src/*.cpp'))+sorted(root.glob('src/contrib/*.cpp'))
    args.work.mkdir(parents=True,exist_ok=True)
    command=json.loads(args.compiler)+['-O0','-fPIC','-DYAML_CPP_STATIC_DEFINE','-I'+str(root/'include'),'-I'+str(root/'src')]
    report={'project':'yaml-cpp','revision':pinned,'repository':'https://github.com/jbeder/yaml-cpp',
        'sources':[str(p.relative_to(root)) for p in paths], 'command':command,'seed':20261117,
        'baseline':{},'profiles':[],'partitions':[]}
    def save():
        (args.work/'results.json').write_text(json.dumps(report,indent=2,ensure_ascii=False))
    def run(argv):
        start=time.perf_counter()
        try:
            p=subprocess.run(argv,capture_output=True,text=True,timeout=120)
            return {'status':'pass' if p.returncode==0 else 'fail','seconds':time.perf_counter()-start,'diagnostics':p.stdout+p.stderr}
        except (OSError,subprocess.TimeoutExpired) as exc:
            return {'status':'error','seconds':time.perf_counter()-start,'diagnostics':str(exc)}
    smoke=args.work/'smoke.cpp';smoke.write_text(SMOKE)
    def link_test(objects,label):
        exe=args.work/(label+'-smoke')
        linked=run([*command,str(smoke),*(str(p) for p in objects),'-o',str(exe)])
        return {'link':linked,'smoke':run([str(exe)]) if linked['status']=='pass' else None}
    baseline=[];objects=[]
    for i,path in enumerate(paths):
        print('baseline',path.name,flush=True)
        obj=args.work/f'baseline-{i}.o';objects.append(obj)
        baseline.append({'source':str(path.relative_to(root)),**run([*command,'-c',str(path),'-o',str(obj)])})
    report['baseline']={'compiles':baseline}
    if any(r['status']!='pass' for r in baseline):
        save();return 2
    report['baseline'].update(link_test(objects,'baseline'));save()
    if report['baseline']['smoke'] is None or report['baseline']['smoke']['status']!='pass':return 2
    checker=Checker(command,timeout=120)
    for path in paths:
        print('prepare',path.name,flush=True)
        checker.prepare([path]);profile=checker.profiles[path.resolve()]
        report['profiles'].append({'source':str(path.relative_to(root)),'seconds':profile.elapsed_seconds});save()
    fast=FastChecker(checker);report['index_seconds']=fast.index_seconds
    rng=random.Random(report['seed'])
    # Every partition covers every source exactly once; lexical and shuffled
    # layouts are predetermined, independent of the checker predictions.
    for style in ['lexical','shuffled']:
        order=list(paths)
        if style=='shuffled':rng.shuffle(order)
        for count in [8,4,2,1]:
            groups=[order[i::count] for i in range(count)]
            entry={'style':style,'group_count':count,'groups':[]}
            report['partitions'].append(entry);objects=[]
            for i,group in enumerate(groups):
                label=f'{style}-{count}-{i}'
                with patch('subprocess.run',side_effect=AssertionError('compiler in candidate scoring')):
                    prediction=fast.check(group)
                src=args.work/(label+'.cpp');obj=args.work/(label+'.o');objects.append(obj)
                src.write_text(''.join(f'#include "{p.as_posix()}"\n' for p in group))
                actual=run([*command,'-c',str(src),'-o',str(obj)])
                pred=asdict(prediction);pred['reason_count']=len(pred['reasons']);pred['reasons']=pred['reasons'][:12]
                entry['groups'].append({'sources':[str(p.relative_to(root)) for p in group],'prediction':pred,'compiler':actual})
                print(label,prediction.status,actual['status'],flush=True);save()
            if all(r['compiler']['status']=='pass' for r in entry['groups']):
                entry.update(link_test(objects,f'{style}-{count}'))
            save()
    report['pair_evaluations']=fast.pair_evaluations
    rows=[r for part in report['partitions'] for r in part['groups']]
    report['summary']={'sources':len(paths),'partitions':len(report['partitions']),'groups':len(rows),
        'matches':sum(r['prediction']['status']==r['compiler']['status'] for r in rows),
        'false_pass':sum(r['prediction']['status']=='pass' and r['compiler']['status']=='fail' for r in rows),
        'false_fail':sum(r['prediction']['status']=='fail' and r['compiler']['status']=='pass' for r in rows),
        'compiler_errors':sum(r['compiler']['status']=='error' for r in rows),
        'prediction_seconds':sum(r['prediction']['elapsed_seconds'] for r in rows),
        'compile_seconds':sum(r['compiler']['seconds'] for r in rows),
        'preparation_seconds':sum(r['seconds'] for r in report['profiles'])+report['index_seconds'],
        'baseline_compile_seconds':sum(r['seconds'] for r in baseline)}
    save();print(json.dumps(report['summary'],indent=2))
    return int(bool(report['summary']['compiler_errors'] or any(p.get('link', {}).get('status') not in {None, 'pass'} or (p.get('smoke') is not None and p['smoke']['status'] != 'pass') for p in report['partitions'])))


if __name__=='__main__':raise SystemExit(main())
