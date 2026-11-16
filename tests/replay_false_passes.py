"""Recheck recorded counterexamples after checker changes, without silent source drift."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from jumbo_helper import Checker,FastChecker
from jumbo_helper.compiler import compile_group


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('log',type=Path)
    parser.add_argument('--output',type=Path,default=ROOT/'out/false-pass-replay.json')
    args=parser.parse_args();results=[]
    for line in args.log.read_text().splitlines():
        item=json.loads(line);changed=[]
        for source in item['inputs']:
            for name,expected in source['dependency_sha256'].items():
                path=Path(name)
                if not path.exists() or hashlib.sha256(path.read_text(encoding='utf-8',errors='replace').encode()).hexdigest()!=expected:
                    changed.append(name)
        if changed:
            results.append({'sources':item['sources'],'status':'input_changed','files':sorted(set(changed))});continue
        paths=[Path(p) for p in item['sources']]
        checker=Checker(item['analyzer']);checker.prepare(paths)
        predicted=FastChecker(checker).check(paths)
        actual=compile_group(paths,item['compiler'])
        status='fixed' if predicted.status==actual.status=='fail' else 'still_missed' if predicted.status=='pass' and actual.status=='fail' else 'not_reproduced'
        results.append({'sources':item['sources'],'status':status,'predicted':predicted.status,'actual':actual.status,'diagnostics':actual.diagnostics})
    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(results,indent=2,ensure_ascii=False))
    print(json.dumps({'total':len(results),**{key:sum(r['status']==key for r in results) for key in ['fixed','still_missed','input_changed','not_reproduced']}},indent=2))
    return int(any(r['status']!='fixed' for r in results))


if __name__=='__main__':raise SystemExit(main())
