"""Run independently specified cases against an external real compiler."""
from __future__ import annotations
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from jumbo_helper import Checker, PreparationError
from jumbo_helper.compiler import compile_group, compile_source
from jumbo_helper.diagnostics import compile_codes
from jumbo_helper.fast import FastChecker
from cases import CASES


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--analyzer', default='["clang++","-std=c++17"]', help='JSON argv prefix')
    parser.add_argument('--compiler', default='["clang++","-std=c++17","-c","{source}","-o","{object}"]', help='JSON argv template')
    parser.add_argument('--report', type=Path, default=ROOT / 'out/differential.json')
    parser.add_argument('--strict', action='store_true', help='unknown predictions also fail the run')
    parser.add_argument('--case', help='substring filter')
    parser.add_argument("--fast",action="store_true",help="measure heuristic predictions including false positives/negatives")
    args = parser.parse_args()
    analyzer, compiler = json.loads(args.analyzer), json.loads(args.compiler)
    rows, errors = [], []
    for case in CASES:
        if args.case and args.case not in case.name:
            continue
        with tempfile.TemporaryDirectory(prefix='jbh case ') as tmp:
            base = Path(tmp)
            contents = {'a.cpp': case.a, 'b.cpp': case.b, **case.headers}
            if case.c is not None:
                contents['c.cpp'] = case.c
            for name, content in contents.items():
                (base / name).write_text(content + '\n')
            paths = [base / name for name in ['a.cpp', 'b.cpp', 'c.cpp'] if name in contents]
            # Validate the fixtures really are individually compilable by the
            # requested compiler, not just the AST analyzer.
            for source in paths:
                baseline = compile_source(source, compiler)
                if baseline.status != 'pass':
                    errors.append(f'{case.name}: invalid baseline {source.name}: {baseline.diagnostics}')
            checker = Checker(analyzer)
            try:
                checker.prepare(paths)
            except PreparationError as exc:
                errors.append(f'{case.name}: {exc}')
                continue
            fast = FastChecker(checker) if args.fast else None
            for direction, ordered in [('forward', paths), ('reverse', list(reversed(paths)))]:
                # A hard guard: candidate queries MUST NOT start a subprocess.
                with patch('subprocess.run', side_effect=AssertionError('compiler invoked during check')):
                    predicted = fast.check(ordered) if fast else checker.check(ordered)
                    cached = fast.check(ordered) if fast else checker.check(ordered)
                    assert cached.status == predicted.status and cached.reasons == predicted.reasons
                actual = compile_group(ordered, compiler)
                desired = case.prediction or ('pass' if case.succeeds else 'fail')
                if direction == 'forward':
                    if actual.status != ('pass' if case.succeeds else 'fail'):
                        errors.append(f'{case.name}: unexpected actual result {actual.status}: {actual.diagnostics}')
                    if not args.fast and predicted.status != desired:
                        errors.append(f'{case.name}: predicted {predicted.status}, expected {desired}: {predicted.reasons}')
                if actual.status not in {'pass', 'fail'}:
                    errors.append(f'{case.name}/{direction}: compiler infrastructure result: {actual.status}')
                rows.append({'name': case.name, 'direction': direction, 'expected_success': case.succeeds if direction == 'forward' else None,
                             'prediction': asdict(predicted), 'compiler': asdict(actual),
                             'diagnostic_codes': compile_codes(actual.diagnostics,len(ordered)) if actual.status == 'fail' else [],
                             'preparation_seconds': sum(p.elapsed_seconds for p in checker.profiles.values()) if direction == 'forward' else 0})
                print(f'{case.name}/{direction}: {predicted.status} / {actual.status}', flush=True)
    known = [r for r in rows if r['prediction']['status'] != 'unknown']
    summary = {'cases': len(rows), 'matches': sum(r['prediction']['status'] == r['compiler']['status'] for r in known),
               'false_pass': sum(r['prediction']['status'] == 'pass' and r['compiler']['status'] == 'fail' for r in rows),
               'false_fail': sum(r['prediction']['status'] == 'fail' and r['compiler']['status'] == 'pass' for r in rows),
               'unknown': len(rows) - len(known), 'errors': len(errors),
               'preparation_seconds': sum(r['preparation_seconds'] for r in rows),
               'checker_seconds': sum(r['prediction']['elapsed_seconds'] for r in rows),
               'compiler_seconds': sum(r['compiler']['seconds'] for r in rows)}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps({'analyzer': analyzer, 'compiler': compiler, 'summary': summary, 'errors': errors, 'cases': rows}, indent=2))
    print(json.dumps(summary, indent=2))
    for error in errors:
        print(error, file=sys.stderr)
    if not rows:
        print('No cases selected', file=sys.stderr)
        return 2
    return int(bool(errors or summary['false_pass'] or summary['false_fail'] or (args.strict and summary['unknown'])))


if __name__ == '__main__':
    raise SystemExit(main())
