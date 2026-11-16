"""Compare prepared-profile predictions with real, unmodified OSS source groups.

Downloads are opt-in (--fetch). Existing checkouts must match the pinned commit.
Full JSON is saved after each group, so partial runs retain diagnostics.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
from itertools import combinations
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from jumbo_helper import Checker, PreparationError
from jumbo_helper.hybrid import HybridChecker
from jumbo_helper.fast import FastChecker
from jumbo_helper.compiler import compile_group, compile_source


def summarize(rows: list[dict]) -> dict:
    counts = {a: {'match': 0, 'wrong': 0, 'unknown': 0, 'error': 0, 'total': 0} for a in ['pass', 'fail']}
    infrastructure = 0
    for row in rows:
        actual = row['compiler']['status']
        if actual not in counts:
            infrastructure += 1
            continue
        predicted = row['prediction']['status']
        key = 'unknown' if predicted == 'unknown' else 'match' if predicted == actual else 'wrong'
        counts[actual][key] += 1
        counts[actual]['total'] += 1
    return {'groups': len(rows), 'actual': counts, 'infrastructure_errors': infrastructure,
            'matches': sum(c['match'] for c in counts.values()),
            'wrong': sum(c['wrong'] for c in counts.values()),
            'unknown': sum(c['unknown'] for c in counts.values()),
            'checker_seconds': sum(r['prediction']['elapsed_seconds'] for r in rows),
            'compiler_seconds': sum(r['compiler']['seconds'] for r in rows)}


def groups(sources: list[str]) -> list[list[str]]:
    ordered = []
    for size in [2, 3]:
        for subset in combinations(sources, size):
            ordered.extend([list(subset), list(reversed(subset))])
    ordered.extend([sources, list(reversed(sources))])
    return [list(group) for group in dict.fromkeys(tuple(group) for group in ordered)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, default=Path(__file__).with_name('external_projects.json'))
    parser.add_argument('--cache-dir', type=Path, default=ROOT / '.tmp/external')
    parser.add_argument('--report', type=Path, default=ROOT / 'out/external.json')
    parser.add_argument('--fetch', action='store_true')
    parser.add_argument('--project', help='project name filter')
    parser.add_argument('--analyzer', default='["clang++", "-std=c++17"]', help='JSON argv prefix; project flags appended')
    parser.add_argument('--compiler', default='["clang++", "-std=c++17", "-c", "{source}", "-o", "{object}"]', help='JSON argv template; project flags appended')
    parser.add_argument('--timeout', type=float, default=120)
    parser.add_argument("--hybrid", action="store_true", help="resolve unknowns with syntax/semantic frontend")
    parser.add_argument("--fast", action="store_true", help="compiler-free heuristic scoring")
    args = parser.parse_args()
    if args.fast and args.hybrid:
        parser.error("choose --fast or --hybrid")
    manifest = json.loads(args.manifest.read_text())
    analyzer = json.loads(args.analyzer)
    compiler = json.loads(args.compiler)
    report = {'mode': 'fast' if args.fast else 'hybrid' if args.hybrid else 'profile', 'analyzer': analyzer, 'compiler': compiler, 'manifest': manifest, 'projects': [], 'errors': []}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    def save():
        report['summary'] = summarize([row for project in report['projects'] for row in project['cases']])
        args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    for project in manifest:
        if args.project and args.project.lower() not in project['name'].lower():
            continue
        root = (args.cache_dir / project['directory']).resolve()
        info = {**project, 'analyzer': [], 'compiler': [], 'baselines': [], 'profiles': [], 'cases': [], 'errors': []}
        report['projects'].append(info)
        if not root.exists() and args.fetch:
            root.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(['git', 'clone', '--depth', '1', '--branch', project['ref'], project['repository'], str(root)], check=True)
        if not (root / '.git').exists():
            info['errors'].append(f'checkout missing: {root}; run with --fetch')
            save()
            continue
        revision = subprocess.run(['git', '-C', str(root), 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(['git', '-C', str(root), 'status', '--porcelain', '--untracked-files=no'], capture_output=True, text=True, check=True).stdout.strip()
        if revision != project['commit'] or dirty:
            info['errors'].append(f'checkout must be clean and at pinned revision: {revision}')
            save()
            continue
        flags = [arg.replace('{root}', str(root)) for arg in project['flags']]
        info['analyzer'], info['compiler'] = [*analyzer, *flags], [*compiler, *flags]
        for name in project['sources']:
            print(f'[{project["name"]}] baseline {name}', flush=True)
            result = compile_source(root / name, info['compiler'], args.timeout)
            info['baselines'].append({'source': name, **asdict(result)})
        if any(result['status'] != 'pass' for result in info['baselines']):
            info['errors'].append('standalone compile failed; no groups from this project tested')
            save()
            continue
        checker = Checker(info['analyzer'], args.timeout)
        for name in project['sources']:
            print(f'[{project["name"]}] prepare {name}', flush=True)
            try:
                checker.prepare([root / name])
            except (PreparationError, RecursionError, OSError) as exc:
                info['errors'].append(f'{name}: {exc}')
                continue
            profile = checker.profiles[(root / name).resolve()]
            info['profiles'].append({'source': name, 'seconds': profile.elapsed_seconds, 'symbols': len(profile.symbols),
                                     'dependencies': len(profile.fingerprints), 'risks': sorted(profile.risks)})
            save()
        if info['errors']:
            continue
        fast = FastChecker(checker) if args.fast else None
        info["index_seconds"] = fast.index_seconds if fast else 0
        hybrid = HybridChecker(checker) if args.hybrid else None
        for names in groups(project['sources']):
            paths = [root / name for name in names]
            # Assert that the purportedly cheap phase cannot start a compiler.
            with patch('subprocess.run', side_effect=AssertionError('process in quick checker')):
                predicted = fast.check(paths) if fast else checker.check(paths)
            profile_prediction = asdict(predicted)
            if hybrid:
                predicted = hybrid.check(paths)
            actual = compile_group(paths, info['compiler'], args.timeout)
            row = {'profile_prediction': profile_prediction, 'sources': names, 'prediction': asdict(predicted), 'compiler': asdict(actual)}
            info['cases'].append(row)
            print(f'[{project["name"]}] {" + ".join(names)}: {predicted.status} / {actual.status}', flush=True)
            save()
        info['pair_evaluations'] = fast.pair_evaluations if fast else 0
        info['frontend_calls'] = hybrid.calls if hybrid else 0
        info['summary'] = summarize(info['cases'])
        del checker
        save()
    if not report['projects']:
        report['errors'].append('no projects selected')
    save()
    print(json.dumps(report['summary'], indent=2))
    return int(bool(report['errors'] or any(p['errors'] for p in report['projects']) or
                    report['summary']['wrong'] or report['summary']['infrastructure_errors']))


if __name__ == '__main__':
    raise SystemExit(main())
