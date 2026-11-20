from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import math
import os
from pathlib import Path
import sys
import time

from .checker import Checker, PreparationError
from .conflicts import explain_conflicts
from .compiler import compile_group
from .hybrid import HybridChecker
from .fast import FastChecker
from .anneal import VerificationError
from .async_anneal import optimize_async
from .export import export_partition
from .config import warning_policy, compiler_command, arguments, CompilerOnlyChecker
from .profile_cache import ProfileCache
from .progress import ProgressLog
from .resume import load_best
from .rejection_audit import RejectionAudit
from .final_build import build_config, verify_partition, write_targets
from .initial_checks import use_initial_checks


def main() -> int:
    parser = argparse.ArgumentParser(description="Optimize C++ jumbo groups with GCC, MSVC, or Clang verification.")
    parser.add_argument("--config", type=Path, required=True, help="JSON analyzer/compiler argv; paths resolved from this file")
    parser.add_argument("--compare", action="store_true", help="also compile each group and report agreement")
    parser.add_argument("--hybrid", action="store_true", help="resolve unknown groups with frontend analysis (starts compiler)")
    parser.add_argument("--fast", action="store_true", help="compiler-free approximate risk scoring")
    parser.add_argument("--conservative", action="store_true", help="legacy checker with unknown results")
    parser.add_argument("--optimize", action="store_true", help="anneal group count; verify improvements with configured compiler")
    parser.add_argument('--initializer',choices=['single','greedy','bisect','split'],default='single',help='initial partition: unchanged, contiguous greedy, exponential/binary probes, or recursive split and adjacent merges')
    parser.add_argument('--anneal',choices=['on','off'],default='on',help='run simulated annealing after initialization (default: on)')
    parser.add_argument('--initial-check',choices=['auto','on','off'],default='auto',help='auto skips upfront checks for compiler-only split without resume; on restores them')
    parser.add_argument('--checker', choices=['indexed','compiler'], default='indexed', help='indexed: Clang preparation and fast checks; compiler: no Clang, real verification only')
    parser.add_argument('--compiler', choices=['clang','gcc','msvc'], help='select a compiler preset')
    parser.add_argument('--compiler-executable', help='override compiler executable path')
    parser.add_argument('--compiler-arg', action='append', default=[], help='extra compiler argument; use --compiler-arg=-O2')
    parser.add_argument('--macro-redefinition',choices=['error','default'],help='preset macro redefinition policy; default disables automatic promotion (MSVC/Clang default: error)')
    parser.add_argument('--warnings-as-errors',action=argparse.BooleanOptionalAction,default=None,help='promote all enabled compiler warnings with /WX or -Werror (presets only)')
    parser.add_argument('--analyzer-executable', help='override the Clang analysis executable')
    parser.add_argument('--analyzer-arg', action='append', default=[], help='extra analysis argument; use --analyzer-arg=-Iinclude')
    parser.add_argument('--working-directory', type=Path, help='compiler working directory; CLI path is relative to caller')
    parser.add_argument('--timeout', type=float, help='seconds per analysis or compile process (config default: 60)')
    parser.add_argument('--profile-cache', type=Path, help='reuse validated Clang preparation profiles')
    parser.add_argument('--print-config', action='store_true', help='print resolved settings without launching a compiler')
    parser.add_argument('--result-file', type=Path, help='write JSON to this file instead of stdout; create parent directories')
    parser.add_argument('--resume', type=Path, help='restart from best_groups in a previous verified result JSON; recompile initial groups')
    parser.add_argument('--log-file', type=Path, default=Path('out/run.log'), help='append progress and full compiler diagnostics as UTF-8 (default: out/run.log)')
    parser.add_argument('--progress-interval', type=float, default=10, help='heartbeat interval in seconds (default: 10)')
    parser.add_argument('--console', choices=['auto','live','scroll'], default='auto', help='auto/live: one-line status on a terminal; scroll: detailed console log (files always keep full logs)')
    parser.add_argument('--audit-rejections',type=int,default=0,metavar='N',help='sample up to N distinct heuristic-rejected groups and compile them after search (additional diagnostic compiles)')
    parser.add_argument('--audit-log',type=Path,default=Path('out/rejection-audit.jsonl'),help='append sampled and checked rejection cases as JSONL')
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--iterations", type=int, default=20000)
    parser.add_argument("--search-seconds", type=float, default=30)
    parser.add_argument('--start-temperature', type=float, default=1.442695)
    parser.add_argument('--end-temperature', type=float, default=0.02)
    parser.add_argument("--jobs", type=int, default=8, help="parallel verification compilers")
    parser.add_argument("--analysis-jobs", type=int, default=1, help="parallel initial Clang analyses")
    parser.add_argument("--failure-log", type=Path, default=Path("out/false-passes.jsonl"))
    parser.add_argument("--output-dir", type=Path, help="write verified jumbo files and manifest into a new directory")
    parser.add_argument('--explain-conflicts', action='store_true',
                        help='include source lines and final group indices for failed combinations in optimization JSON')
    parser.add_argument('--standalone', action='append', default=[], metavar='SOURCE',
                        help='compile this configured source directly and keep it out of jumbo files (repeatable)')
    parser.add_argument('--final-build', action='store_true', help='rebuild the configured VC++ library and consumer')
    parser.add_argument('--repair-link', action='store_true', help='verify final build and retry duplicate-symbol failures with original sources')
    args = parser.parse_args()
    if (args.final_build or args.repair_link or args.standalone) and not (args.optimize or args.print_config):
        parser.error('final build and standalone options require --optimize')
    if args.explain_conflicts and not args.optimize:
        parser.error('--explain-conflicts requires --optimize')
    if not args.optimize and (args.initializer!='single' or args.anneal!='on' or args.initial_check!='auto'):
        parser.error('--initializer and --anneal require --optimize')
    if sum([args.fast, args.hybrid, args.conservative]) > 1:
        parser.error("choose one of --fast, --hybrid, --conservative")
    if args.optimize and (args.hybrid or args.conservative):
        parser.error("optimization uses the fast checker")
    if args.checker=='compiler' and (args.compare or args.fast or args.hybrid or args.conservative or not(args.optimize or args.print_config)):
        parser.error('--checker compiler requires --optimize (or --print-config) and no other checker mode')
    if args.output_dir and not args.optimize:
        parser.error("--output-dir requires --optimize")
    if args.resume and not args.optimize:
        parser.error('--resume requires --optimize')
    if args.audit_rejections<0 or (args.audit_rejections and (not args.optimize or args.checker!='indexed')):
        parser.error('--audit-rejections must be nonnegative and requires --optimize --checker indexed')
    original_directory=Path.cwd()
    run_started=time.perf_counter()
    progress=None
    for name in ['config','output_dir','failure_log','result_file','profile_cache','working_directory','log_file','resume','audit_log']:
        value=getattr(args,name)
        if value is not None:setattr(args,name,value.resolve())
    def emit(value):
        data=json.dumps(value,indent=2,ensure_ascii=False)
        if args.result_file:
            args.result_file.parent.mkdir(parents=True,exist_ok=True)
            args.result_file.write_text(data+'\n',encoding='utf-8')
        else:print(data)
    try:
        if not math.isfinite(args.progress_interval) or args.progress_interval<=0:
            raise ValueError('--progress-interval must be positive and finite')
        if args.log_file in [args.config,args.result_file,args.failure_log]:
            raise ValueError('--log-file must differ from config, result-file and failure-log')
        if args.resume and args.resume in [args.log_file,args.result_file,args.failure_log]:
            raise ValueError('--resume must differ from log-file, result-file and failure-log; preserve the previous result')
        if args.audit_rejections and args.audit_log in [args.config,args.result_file,args.log_file,args.failure_log,args.resume]:
            raise ValueError('--audit-log must differ from other inputs and logs')
        if not args.print_config:progress=ProgressLog(args.log_file,args.progress_interval,args.console,workers=args.jobs)
        if args.output_dir and args.output_dir.exists():
            raise ValueError('output directory already exists: '+str(args.output_dir))
        config = json.loads(args.config.read_text(encoding='utf-8-sig'))
        if not isinstance(config,dict):raise ValueError('config must be a JSON object')
        base = args.config.resolve().parent
        source_names=arguments(config['sources'],'sources')
        sources = {name: (base / name).resolve() for name in source_names}
        if len(set(sources.values()))!=len(source_names):raise ValueError('sources must be distinct')
        missing=[str(path) for path in sources.values() if not path.is_file()]
        if missing:raise ValueError('source files do not exist:\n'+'\n'.join(missing))
        groups = config.get("groups", [config["sources"]])
        if not isinstance(groups,list) or not groups:raise ValueError('groups must be a nonempty array')
        for group in groups:
            arguments(group,'group')
            if len(set(group))!=len(group) or any(name not in sources for name in group):raise ValueError('group contains duplicate or unknown sources')
        timeout = args.timeout if args.timeout is not None else config.get("timeout_seconds", 60)
        if not isinstance(timeout,(int,float)) or not math.isfinite(timeout) or timeout<=0:raise ValueError('timeout must be positive and finite')
        if args.jobs<1 or args.analysis_jobs<1 or args.iterations<1:raise ValueError('worker counts and iterations must be positive')
        if not math.isfinite(args.search_seconds) or args.search_seconds<=0:raise ValueError('search seconds must be positive and finite')
        if not all(math.isfinite(t) for t in [args.start_temperature,args.end_temperature]) or not 0<args.end_temperature<=args.start_temperature:
            raise ValueError('temperatures must satisfy 0 < end <= start')
        initial_groups=load_best(args.resume,sources.values()) if args.resume else None
        fixed=config.get('standalone_sources',[])
        if not isinstance(fixed,list) or any(not isinstance(name,str) for name in fixed):
            raise ValueError('standalone_sources must be a list of source paths')
        pinned={(base/name).resolve() for name in fixed+args.standalone}
        if args.resume:
            prior=json.loads(args.resume.read_text(encoding='utf-8-sig'))
            inherited=prior.get('standalone_sources',[])
            if not isinstance(inherited,list) or any(not isinstance(p,str) for p in inherited):
                raise ValueError('invalid standalone_sources in resume result')
            pinned.update(Path(p).resolve() for p in inherited)
        if not pinned.issubset(sources.values()):
            raise ValueError('standalone sources must be listed in sources')
        if pinned and not (args.optimize or args.print_config):
            raise ValueError('standalone sources require --optimize')
        final_options=build_config(config.get('final_build'),base) if args.final_build or args.repair_link else None
        initial_count=(sum(len(pinned.intersection(group)) + bool(set(group)-pinned)
                           for group in initial_groups) if initial_groups is not None else len(sources))
        precheck=use_initial_checks(args.initial_check,args.initializer,args.checker=='compiler',args.resume is not None)
        directory=args.working_directory or original_directory
        if not args.working_directory and 'working_directory' in config:
            if not isinstance(config['working_directory'],str):raise ValueError('working_directory must be a string')
            directory=(base/config['working_directory']).resolve()
        if not directory.is_dir():raise ValueError('working directory does not exist: '+str(directory))
        policy=warning_policy(config.get('compiler'),args.compiler,args.macro_redefinition,args.warnings_as_errors)
        command=compiler_command(config.get('compiler'),args.compiler,args.compiler_executable,args.compiler_arg,
                                 macro_redefinition=args.macro_redefinition,warnings_as_errors=args.warnings_as_errors)
        analyzer=None
        if args.checker=='indexed':
            analyzer=arguments(config.get('analyzer',['clang++','-std=c++17']),'analyzer')
            if args.analyzer_executable:analyzer[0]=args.analyzer_executable
            analyzer.extend(args.analyzer_arg)
            if Path(analyzer[0]).name.lower() in {'cl','cl.exe','gcc','gcc.exe','g++','g++.exe','clang-cl','clang-cl.exe'}:
                raise ValueError('indexed analysis requires clang++ (GCC-style arguments); use --checker compiler to run without Clang')
        settings={'warning_policy':policy,'verification_scope':'configured_compile_only','checker':args.checker,'compiler':command,'analyzer':analyzer,'working_directory':str(directory),
                  'sources':[str(p) for p in sources.values()],'jobs':args.jobs,'analysis_jobs':args.analysis_jobs,
                  'timeout_seconds':timeout,'start_temperature':args.start_temperature,'end_temperature':args.end_temperature}
        if final_options:
            settings['verification_scope']='configured_vcxproj_lib_and_consumer_link'
        settings.update(standalone_sources=sorted(map(str,pinned)),final_build=final_options,repair_link=args.repair_link)
        settings['resume']=str(args.resume) if args.resume else None
        settings['initial_group_count']=initial_count
        settings['audit_rejections']=args.audit_rejections
        settings['initializer']=args.initializer
        settings['anneal']=args.anneal=='on'
        settings['initial_check']=args.initial_check
        settings['initial_check_performed']=precheck
        if args.print_config:
            emit(settings);return 0
        os.chdir(directory)
        progress.write('CONFIG '+json.dumps(settings,ensure_ascii=False))
        progress.write('WARNING POLICY '+json.dumps(policy,ensure_ascii=False))
        progress.write('VERIFICATION SCOPE '+settings['verification_scope'])
        progress.write('LOG FILE '+str(args.log_file))
        progress.set_totals(initial_count,len(sources))
        if args.optimize:
            progress.write(f'START sources={len(sources)}, initial_groups={initial_count} '
                           + (f'(resume from {args.resume}; reverify with current settings)' if args.resume else '(one source per group)'))
            progress.write(f'SA SETTINGS initializer={args.initializer}, anneal={args.anneal}, seed={args.seed}, iterations={args.iterations}, search_seconds={args.search_seconds:g}, '
                           f'temperature={args.start_temperature:g}->{args.end_temperature:g} (exponential), '
                           f'jobs={args.jobs}, analysis_jobs={args.analysis_jobs}')
        preparation_started = time.perf_counter()
        checker=None;cache_hits=0
        if analyzer is not None:
            progress.phase(f'Clang preparation: {len(sources)} sources, {args.analysis_jobs} workers')
            checker=Checker(analyzer, timeout=timeout)
            cache=ProfileCache(args.profile_cache,analyzer) if args.profile_cache else None
            if cache:
                for path in sources.values():
                    profile=cache.load(path)
                    if profile:
                        checker.profiles[path]=profile;cache_hits+=1
                        progress.analysis_completed(len(checker.profiles))
                        progress.write('ANALYSIS CACHE HIT '+str(path))
            def prepared(profile):
                progress.analysis_completed(len(checker.profiles))
                progress.write(f'ANALYSIS PASS {len(checker.profiles)}/{len(sources)} ({profile.elapsed_seconds:.2f}s) {profile.path}')
                progress.phase(f'Clang analysis {len(checker.profiles)}/{len(sources)}')
                if cache:cache.save(profile)
            checker.prepare(list(sources.values()), workers=args.analysis_jobs,on_prepared=prepared,
                            on_error=lambda path,exc:progress.write(f'ANALYSIS FAIL {path}\n{exc}'))
        preparation_wall = time.perf_counter() - preparation_started
        progress.phase('building checker index' if checker else 'compiler-only mode (no Clang preparation)')
        hybrid = HybridChecker(checker, config.get("frontend")) if args.hybrid else None
        fast = CompilerOnlyChecker() if analyzer is None else FastChecker(checker) if not args.hybrid and not args.conservative else None
        if args.optimize:
            audit=RejectionAudit(args.audit_rejections,args.audit_log) if args.audit_rejections else None
            result = optimize_async(list(sources.values()), fast, command, seed=args.seed,
                              iterations=args.iterations, seconds=args.search_seconds,
                              compile_timeout=timeout,
                              start_temperature=args.start_temperature,end_temperature=args.end_temperature,
                              workers=args.jobs, failure_log=args.failure_log,on_event=progress.event,on_phase=progress.phase,
                              on_progress=progress.update_search,
                              initial_groups=initial_groups,
                              initializer=args.initializer,anneal=args.anneal=='on',
                              initial_check=args.initial_check,standalone=pinned,
                              on_rejection=audit.offer if audit else None,
                              on_improvement=lambda event:progress.write(f"BEST {event['groups']} groups, iteration={event['iteration']}"))
            result['standalone_sources']=sorted(map(str,pinned))
            result['compile_verified']=result['verified']
            if final_options and result['verified']:
                report,winner=verify_partition(result['best_groups'],result['standalone_sources'],
                                               final_options,args.repair_link,progress)
                result['final_build']=report
                result['search_best_groups']=result['best_groups']
                if winner:
                    result['best_groups'],result['standalone_sources']=winner
                    result['best_group_count']=len(winner[0])
                else:
                    result.update(verified=False,best_groups=[],best_group_count=None,
                                  stop_reason='final_build_failed')
                progress.write(f"FINAL BUILD verified={report['verified']}, attempts={len(report['attempts'])}")
            if args.explain_conflicts:
                result['conflicts'] = explain_conflicts(result)
                progress.write(f"CONFLICT REPORT {len(result['conflicts'])} failed combinations in result JSON")
            result["preparation_seconds"] = preparation_wall
            result["preparation_worker_seconds"] = sum(p.elapsed_seconds for p in checker.profiles.values()) if checker else 0
            result["index_seconds"] = fast.index_seconds
            result['configuration']=settings
            result['cache_hits']=cache_hits
            result['approximate_checker_used']=checker is not None
            if audit:
                result['rejection_audit']=audit.run(fast,command,args.jobs,timeout,progress)
            if args.output_dir and result['verified']:
                result['jumbo_files']=[str(p) for p in export_partition(result,args.output_dir,command)]
                if final_options:
                    result['msbuild_targets']=str(write_targets(args.output_dir,result['best_groups'],
                                                                 set(result['standalone_sources']),final_options))
            elif args.output_dir:
                result['export_skipped']=result['stop_reason']
            result['run_seconds']=time.perf_counter()-run_started
            progress.finish_display()
            emit(result)
            progress.summary(result)
            progress.write(f"DONE verified={result['verified']}, groups={result['best_group_count']}, compiles={result['compile_calls']}")
            return 0 if result['verified'] else 2
        progress.phase('checking configured groups')
        results = []
        for group in groups:
            paths = [sources[name] for name in group]
            row = {"sources": group, "prediction": asdict(fast.check(paths) if fast else hybrid.check(paths) if hybrid else checker.check(paths))}
            if args.compare:
                progress.event({'event':'compile_start','sources':[str(p) for p in paths]})
                actual = compile_group(paths, command, timeout)
                progress.event({'event':'compile_end','sources':[str(p) for p in paths],**asdict(actual)})
                row["compiler"] = asdict(actual)
                row["matches"] = row["prediction"]["status"] == actual.status and actual.status in {"pass", "fail"}
            results.append(row)
            progress.write('PREDICTION '+row['prediction']['status'].upper()+' '+', '.join(group))
        progress.finish_display()
        emit({"configuration":settings,"cache_hits":cache_hits,"preparation_seconds": preparation_wall, "preparation_worker_seconds": sum(p.elapsed_seconds for p in checker.profiles.values()), "index_seconds": fast.index_seconds if fast else 0, "frontend_calls": hybrid.calls if hybrid else 0, "results": results})
        code=1 if args.compare and any(not r["matches"] for r in results) else 0
        progress.write(f'DONE exit={code}')
        return code
    except (OSError, ValueError, KeyError, PreparationError, VerificationError) as exc:
        if progress:progress.write('ERROR '+str(exc))
        else:print(str(exc), file=sys.stderr)
        return 2
    finally:
        if progress:progress.close()
        os.chdir(original_directory)


if __name__ == "__main__":
    raise SystemExit(main())
