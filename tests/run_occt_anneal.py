"""Reproducible 339 / 1186 source OCCT experiments (unmodified upstream)."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import json
import gzip
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from jumbo_helper import Checker, FastChecker
from jumbo_helper.profile_cache import ProfileCache
from jumbo_helper.async_anneal import optimize_async
from jumbo_helper.compiler import compile_group

REVISION = 'bd2a789f15235755ce4d1a3b07379a2e062fdc2e'
KITS = ['TKernel', 'TKMath', 'TKG2d', 'TKG3d', 'TKGeomBase', 'TKBRep', 'TKGeomAlgo']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=Path('/tmp/jbh-occt'))
    parser.add_argument('--size', type=int, choices=[339, 1186], default=339)
    parser.add_argument('--seconds', type=float, default=180)
    parser.add_argument('--seed', type=int, default=0)
    parser.add_argument('--jobs', type=int, default=8)
    parser.add_argument('--recorded-cases', nargs='*', type=Path, default=[])
    args = parser.parse_args()
    source = args.source.resolve()
    assert subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip() == REVISION
    assert not subprocess.check_output(['git','-C',str(source),'status','--porcelain','--untracked-files=no'],text=True).strip()
    include = source.parent / 'jbh-occt-include'
    include.mkdir(exist_ok=True)
    for directory in (source/'src').iterdir():
        if directory.is_dir():
            for path in directory.iterdir():
                if path.suffix in {'.hxx','.lxx','.gxx','.h'} and not (include/path.name).exists():
                    (include/path.name).symlink_to(path)
    paths = []
    kits = KITS[:2] if args.size == 339 else KITS
    for kit in kits:
        for package in (source/'src'/kit/'PACKAGES').read_text().split():
            paths.extend(sorted((source/'src'/package).glob('*.cxx')))
    assert len(paths) == args.size
    analyzer = ['clang++','-std=c++17','--gcc-install-dir=/usr/lib/gcc/x86_64-linux-gnu/13','-O0','-I'+str(include)]
    compiler = [*analyzer,'-c','{source}','-o','{object}']
    output = ROOT/f'out/occt-{args.size}-{args.seed}.json'
    failure_log = ROOT/f'out/false-passes/occt-{args.size}-{time.time_ns()}.jsonl'
    report = {'revision':REVISION, 'kits':kits, 'sources':[str(p) for p in paths],
              'analyzer':analyzer,'compiler':compiler,'jobs':args.jobs,'cache_hits':0}
    def save():
        output.parent.mkdir(exist_ok=True)
        output.write_text(json.dumps(report,indent=2))
    total = time.perf_counter()
    checker = Checker(analyzer,180)
    cache = ProfileCache(source.parent/'jbh-occt-profiles',analyzer)
    cache_start = time.perf_counter()
    for number, path in enumerate(paths, 1):
        profile = cache.load(path)
        if profile:
            checker.profiles[path] = profile
            report['cache_hits'] += 1
        if number % 100 == 0:
            print('cache inspected', number, '/', len(paths), flush=True)
    report['cache_load_seconds'] = time.perf_counter()-cache_start
    print('cache hits',report['cache_hits'],flush=True)
    count = report['cache_hits']
    def prepared(profile):
        nonlocal count
        cache.save(profile)
        count += 1
        if count % 10 == 0: print('prepared',count,'/',len(paths),flush=True)
    prepare_start = time.perf_counter()
    checker.prepare(paths,workers=args.jobs,on_prepared=prepared)
    report['preparation_wall_seconds'] = time.perf_counter()-prepare_start
    fast = FastChecker(checker)
    report['index_seconds'] = fast.index_seconds
    report['singleton_prediction_failures'] = [str(p) for p in paths if fast.check_status([p]) != 'pass']
    save()
    assert not report['singleton_prediction_failures'], 'false singleton collisions; inspect checker before searching'
    print('prepared all; index',fast.index_seconds,flush=True)
    if args.recorded_cases:
        report['recorded_predictions'] = []
        for logfile in args.recorded_cases:
            opener = gzip.open if logfile.suffix == '.gz' else open
            with opener(logfile, 'rt') as records:
                for line in records:
                    record = json.loads(line)
                    group = [Path(p) for p in record['sources']]
                    report['recorded_predictions'].append({'sources':record['sources'],
                        'prediction':fast.check_status(group), 'recorded_actual':record['actual']['status']})
        save()
        print('recorded misses',sum(r['prediction'] != r['recorded_actual'] for r in report['recorded_predictions']),
              '/',len(report['recorded_predictions']),flush=True)
    positive=[paths[i] for i in [0,20,50,80,120,150,180,210,240,270,300,338]]
    report['positive_control']={'sources':[str(p) for p in positive],
        'prediction':fast.check_status(positive),'compiler':asdict(compile_group(positive,compiler,180))}
    save()
    assert report['positive_control']['prediction']==report['positive_control']['compiler']['status']=='pass'
    # A real all-in-one negative control, independent of search.
    report['all_in_one'] = asdict(compile_group(paths,compiler,180))
    report['all_in_one_prediction'] = {'status':fast.check_status(paths)}
    save()
    print('all in one',report['all_in_one']['status'],flush=True)
    def improved(event):
        print('best',event,flush=True)
    report['result'] = optimize_async(paths,fast,compiler,seed=args.seed,iterations=200000,
        seconds=args.seconds,max_compiles=len(paths)+2000,workers=args.jobs,compile_timeout=180,
        failure_log=failure_log,on_improvement=improved)
    save()
    print('search done',report['result']['best_group_count'],flush=True)
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        report['final_recheck'] = [asdict(r) for r in pool.map(
            lambda group:compile_group([Path(p) for p in group],compiler,180),report['result']['best_groups'])]
    report['wall_seconds'] = time.perf_counter()-total
    save()
    assert all(r['status']=='pass' for r in report['final_recheck'])
    print('DONE',args.size,report['result']['best_group_count'],report['wall_seconds'],flush=True)


if __name__ == '__main__':
    # Warm profiles can occupy a large parent heap. Spawn clean analysis
    # workers rather than copying that heap into every forked process.
    import multiprocessing
    multiprocessing.set_start_method('spawn')
    main()
