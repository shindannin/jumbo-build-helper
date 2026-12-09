from __future__ import annotations

from dataclasses import asdict
import json
import math
import os
from pathlib import Path
import sys
import time
import traceback

from .cli import parse_args
from .checker import Checker, PreparationError
from .conflicts import explain_conflicts
from .compiler import compile_group
from .fast import FastChecker
from .anneal import VerificationError
from .async_anneal import optimize_async
from .export import export_partition
from .config import warning_policy, compiler_command, arguments, CompilerOnlyChecker
from .post_repair import include_directories, repair_search_result
from .macro_redefinition import macro_errors_enabled
from .link_risk import CandidateLinkScreen, predict as predict_link_risk
from .context_index import ContextIndex
from .profile_cache import ProfileCache
from .progress import ProgressLog
from .project_inputs import discover_project_wrappers
from .resume import read_plan
from .link_origin import repair_from_log
from .rejection_audit import RejectionAudit
from .final_build import build_config, verify_partition, write_targets
from .initial_checks import use_initial_checks


LINK_REPAIR_STEP = 'Repairing duplicate link symbols'


def run_steps(args, precheck):
    steps = ['Reading configuration']
    if args.repair_link and not args.resume:
        steps.append('Inspecting active VC++ project inputs')
    if args.link_log:
        steps.append('Locating standalone definitions from saved link log')
    if args.checker == 'indexed':
        steps.append('Analyzing sources and building index')
    if args.optimize:
        if precheck:
            steps.append('Verifying initial groups')
        if args.initializer != 'single':
            steps.append(f'Initializing groups ({args.initializer})')
        if args.initializer == 'split':
            steps.append('Checking adjacent merges')
        if args.anneal == 'on':
            steps.append('Annealing and verifying candidates')
        if args.repair_link_risk:
            steps.append('Checking and repairing link risks')
        if args.final_build or args.repair_link:
            steps.append('Building library and consumer')
        if args.repair_link:
            steps.append(LINK_REPAIR_STEP)
        if args.explain_conflicts:
            steps.append('Collecting conflict details')
        if args.audit_rejections:
            steps.append('Auditing rejected groups')
        if args.output_dir:
            steps.append('Exporting jumbo files')
    else:
        steps.append('Checking configured groups')
    return steps + ['Writing results']


def main() -> int:
    args = parse_args()
    original_directory=Path.cwd()
    run_started=time.perf_counter()
    progress=None
    for name in ['config','run_dir','output_dir','failure_log','result_file','profile_cache','working_directory','log_file','resume','audit_log','link_log']:
        value=getattr(args,name)
        if value is not None:setattr(args,name,value.resolve())
    config_dump = args.result_file
    if args.run_dir and args.result_file is None:
        args.result_file = args.run_dir/'result.json'

    def emit(value, path):
        data=json.dumps(value,indent=2,ensure_ascii=False)
        if path:
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(data+'\n',encoding='utf-8')
        else:print(data)
    try:
        if not math.isfinite(args.progress_interval) or args.progress_interval<=0:
            raise ValueError('--progress-interval must be positive and finite')
        if args.result_file == args.config:
            raise ValueError('result-file must differ from the config file')
        if args.log_file in [args.config,args.result_file,args.failure_log]:
            raise ValueError('--log-file must differ from config, result-file and failure-log')
        if args.link_log and args.link_log in [args.config, args.resume, args.result_file, args.failure_log,
                                               args.log_file, args.audit_log]:
            raise ValueError('--link-log must be a separate saved build log')
        if args.resume and args.resume in [args.log_file,args.result_file,args.failure_log]:
            raise ValueError('--resume must differ from log-file, result-file and failure-log; preserve the previous result')
        if args.audit_rejections and args.audit_log in [args.config,args.result_file,args.log_file,args.failure_log,args.resume]:
            raise ValueError('--audit-log must differ from other inputs and logs')
        if not args.print_config:
            if args.run_dir:
                try:
                    args.run_dir.mkdir(parents=True, exist_ok=False)
                except FileExistsError:
                    raise ValueError(f'run directory already exists: {args.run_dir}. Choose a new --run-dir or omit it.') from None
            progress=ProgressLog(args.log_file,args.progress_interval,args.console,workers=args.jobs,link_report=(args.final_build or args.repair_link or args.repair_link_risk))
            if args.run_dir:
                progress.write(f'RUN DIRECTORY {args.run_dir}')
        precheck=use_initial_checks(args.initial_check,args.initializer,args.checker=='compiler',args.resume is not None)
        steps = run_steps(args, precheck)
        if progress:
            progress.set_plan(steps)
        if not args.print_config and args.output_dir and args.output_dir.exists():
            raise ValueError('output directory already exists: '+str(args.output_dir))
        config = json.loads(args.config.read_text(encoding='utf-8-sig'))
        if not isinstance(config,dict):raise ValueError('config must be a JSON object')
        base = args.config.resolve().parent
        final_options=build_config(config.get('final_build'),base) if args.final_build or args.repair_link else None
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
        initial_groups=None
        resume_plan=None
        saved_repair=None
        fixed=config.get('standalone_sources',[])
        if not isinstance(fixed,list) or any(not isinstance(name,str) for name in fixed):
            raise ValueError('standalone_sources must be a list of source paths')
        pinned={(base/name).resolve() for name in fixed+args.standalone}
        if args.resume:
            resume_plan = read_plan(args.resume, sources.values(), for_repair=args.repair_link)
            initial_groups = resume_plan.groups
            pinned.update(resume_plan.standalone)
        if not pinned.issubset(sources.values()):
            raise ValueError('standalone sources must be listed in sources')
        if pinned and not (args.optimize or args.print_config):
            raise ValueError('standalone sources require --optimize')
        if final_options:
            final_options['jobs'] = args.jobs
            final_options['fast_repair'] = args.repair_link_fast
            final_options['repair_inputs'] = args.repair_link
        initial_count=(sum(len(pinned.intersection(group)) + bool(set(group)-pinned)
                           for group in initial_groups) if initial_groups is not None else len(sources))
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
        settings.update(standalone_sources=sorted(map(str,pinned)),final_build=final_options,repair_link=args.repair_link,
                        steps=steps)
        settings.update(config_file=str(args.config), run_dir=str(args.run_dir) if args.run_dir else None,
                        output_dir=str(args.output_dir) if args.output_dir else None,
                        result_file=str(args.result_file) if args.result_file else None, log_file=str(args.log_file),
                        failure_log=str(args.failure_log), audit_log=str(args.audit_log), console=args.console,
                        progress_interval=args.progress_interval, iterations=args.iterations,
                        search_seconds=args.search_seconds, seed=args.seed)
        settings['repair_link_risk']=args.repair_link_risk
        settings['resume']=str(args.resume) if args.resume else None
        settings['link_log']=str(args.link_log) if args.link_log else None
        settings['initial_group_count']=initial_count
        settings['audit_rejections']=args.audit_rejections
        settings['initializer']=args.initializer
        settings['prepare_contexts']=args.prepare_contexts
        settings['anneal']=args.anneal=='on'
        settings['initial_check']=args.initial_check
        settings['initial_check_performed']=precheck
        if args.print_config:
            emit(settings, config_dump);return 0
        os.chdir(directory)
        previous_wrappers = resume_plan.wrappers if resume_plan else {}
        if args.repair_link and not args.resume:
            progress.enter_step('Inspecting active VC++ project inputs')
            previous_wrappers = discover_project_wrappers(final_options, sources.values(), progress)
        if final_options and previous_wrappers:
            final_options = {**final_options, 'previous_wrappers': previous_wrappers}
        if args.repair_link:
            final_options["include_dirs"] = list(map(str, include_directories(command)))
        if args.link_log:
            progress.enter_step('Locating standalone definitions from saved link log')
            saved_repair = repair_from_log(resume_plan, args.link_log, include_directories(command),
                                           progress, args.jobs)
            pinned.update(map(Path, saved_repair["standalone_sources"]))
            settings['standalone_sources'] = sorted(map(str, pinned))
            initial_count = sum(len(pinned.intersection(g)) + bool(set(g)-pinned) for g in initial_groups)
            settings['initial_group_count'] = initial_count
        if progress.link_report:
            progress.write(f'LINK SETTINGS python={sys.version.split()[0]} os={sys.platform} '
                           f'checker={args.checker} fast_repair={args.repair_link_fast} jobs={args.jobs} '
                           f'build={final_options and final_options["configuration"]} '
                           f'platform={final_options and final_options["platform"]} '
                           f'msbuild_timeout={final_options and final_options["timeout_seconds"]}')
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
            progress.enter_step('Analyzing sources and building index')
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
        contexts = None
        if args.prepare_contexts:
            progress.phase('Preparing standalone macro and packing contexts')
            contexts = ContextIndex(checker, args.analysis_jobs, progress.task_detail)
            settings['context_variants'] = dict(analyzed=len(contexts.prepared), failures=len(contexts.failures),
                                                omitted=contexts.omitted)
            progress.write('CONTEXT INDEX ' + json.dumps(settings['context_variants']))
        preparation_wall = time.perf_counter() - preparation_started
        progress.phase('building checker index' if checker else 'compiler-only mode (no Clang preparation)')
        macro_errors = macro_errors_enabled(command)
        fast = CompilerOnlyChecker() if analyzer is None else FastChecker(checker, macro_errors=macro_errors, contexts=contexts) if not args.hybrid and not args.conservative else None
        if args.optimize:
            audit=RejectionAudit(args.audit_rejections,args.audit_log) if args.audit_rejections else None
            def search_phase(message):
                prefix = message.partition(':')[0]
                if prefix == 'initial verification':
                    progress.enter_step('Verifying initial groups')
                elif prefix == f'{args.initializer} initialization':
                    progress.enter_step(f'Initializing groups ({args.initializer})')
                elif prefix == 'split cleanup':
                    progress.enter_step('Checking adjacent merges')
                elif prefix == 'annealing':
                    progress.enter_step('Annealing and verifying candidates')
                progress.phase(message)

            screen = None
            link_attempts = []
            last_link_report = None
            if args.anneal == 'on' and (args.repair_link_risk or args.repair_link):
                screen = CandidateLinkScreen(include_directories(command), macro_errors=macro_errors,
                                             archive_standalone=pinned if args.repair_link else ())

            def verify_link(state):
                nonlocal last_link_report
                groups = [list(map(str, group)) for group in state]
                report, _ = verify_partition(groups, sorted(map(str, pinned)), final_options, False, progress)
                last_link_report = report
                link_attempts.append(report['attempts'][0])
                progress.write(f"SEARCH LINK verified={report['verified']} groups={len(groups)}")
                progress.phase('annealing: resuming search')
                return report['verified']

            result = optimize_async(list(sources.values()), fast, command, seed=args.seed,
                              iterations=args.iterations, seconds=args.search_seconds,
                              compile_timeout=timeout,
                              start_temperature=args.start_temperature,end_temperature=args.end_temperature,
                              workers=args.jobs, failure_log=args.failure_log,on_event=progress.event,on_phase=search_phase,
                              on_progress=progress.update_search,
                              initial_groups=initial_groups, link_screen=screen,
                              verify_link=verify_link if screen and final_options and not args.repair_link_fast else None,
                              initializer=args.initializer,anneal=args.anneal=='on',
                              initial_check=args.initial_check,standalone=pinned,
                              on_rejection=audit.offer if audit else None,
                              on_improvement=lambda event:progress.write(f"BEST {event['groups']} groups, iteration={event['iteration']}"))
            result['standalone_sources']=sorted(map(str,pinned))
            result['compile_verified']=result['verified']
            if saved_repair:
                result['link_log_repair'] = saved_repair
            if previous_wrappers:
                result['replaced_jumbo_groups'] = previous_wrappers
            if progress.link_report:
                result['link_report_file'] = progress.link_report.name
            if screen is not None:
                progress.write('SEARCH LINK SCREEN ' + json.dumps(result['stats']['link_screen']))
            if link_attempts:
                result['search_link_attempts'] = link_attempts
            if args.repair_link_risk and result['verified']:
                progress.enter_step('Checking and repairing link risks')
                repair_search_result(result, command, args.jobs, timeout, progress, defer_to_link=args.repair_link)
            if final_options and result['verified']:
                progress.enter_step('Building library and consumer')
                # A later failed build may have overwritten the products. Reuse
                # only the last actual build and only for exactly the same inputs.
                last = link_attempts[-1] if link_attempts else None
                if (last and last_link_report['verified'] and last['groups'] == result['best_groups']
                        and last['standalone_sources'] == result['standalone_sources']):
                    report = last_link_report
                    winner = (last['groups'], last['standalone_sources'])
                    progress.write('FINAL BUILD reusing matching last successful consumer link')
                else:
                    report,winner=verify_partition(result['best_groups'],result['standalone_sources'],
                                                   final_options,args.repair_link,progress,
                                                   on_repair=lambda: progress.enter_step(LINK_REPAIR_STEP))
                if args.repair_link and report['verified'] and len(report['attempts']) == 1:
                    progress.write('LINK REPAIR unnecessary: the partition passed its first library and consumer build')
                result['final_build']=report
                result.setdefault('search_best_groups', result['best_groups'])
                if winner:
                    result['best_groups'],result['standalone_sources']=winner
                    result['best_group_count']=len(winner[0])
                else:
                    result.update(verified=False,best_groups=[],best_group_count=None,
                                  stop_reason='final_build_failed')
                progress.write(f"FINAL BUILD verified={report['verified']}, attempts={len(report['attempts'])}")
            if args.explain_conflicts:
                progress.enter_step('Collecting conflict details')
                result['conflicts'] = explain_conflicts(result)
                progress.write(f"CONFLICT REPORT {len(result['conflicts'])} failed combinations in result JSON")
            result["preparation_seconds"] = preparation_wall
            result["preparation_worker_seconds"] = sum(p.elapsed_seconds for p in checker.profiles.values()) if checker else 0
            result["index_seconds"] = fast.index_seconds
            result['configuration']=settings
            result['cache_hits']=cache_hits
            result['approximate_checker_used']=checker is not None
            if audit:
                progress.enter_step('Auditing rejected groups')
                result['rejection_audit']=audit.run(fast,command,args.jobs,timeout,progress)
            if args.output_dir and result['verified']:
                progress.enter_step('Exporting jumbo files')
                result['jumbo_files']=[str(p) for p in export_partition(result,args.output_dir,command)]
                if final_options:
                    result['msbuild_targets']=str(write_targets(args.output_dir,result['best_groups'],
                                                                 set(result['standalone_sources']),final_options))
            elif args.output_dir:
                result['export_skipped']=result['stop_reason']
            result['run_seconds']=time.perf_counter()-run_started
            progress.enter_step('Writing results')
            progress.finish_display()
            emit(result, args.result_file)
            progress.summary(result)
            if args.run_dir:
                progress.write(f'SUMMARY result: {args.result_file}')
                if result['verified']:
                    progress.write(f'SUMMARY jumbo files: {args.output_dir}')
            progress.write(f"DONE verified={result['verified']}, groups={result['best_group_count']}, compiles={result['compile_calls']}")
            return 0 if result['verified'] else 2
        progress.enter_step('Checking configured groups')
        hybrid = None
        if args.hybrid:
            from .hybrid import HybridChecker
            hybrid = HybridChecker(checker, config.get('frontend'))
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
        extra = {}
        if contexts is not None:
            flat = [name for group in groups for name in group]
            if len(flat) == len(sources) and set(flat) == set(sources):
                progress.phase('Checking external symbols across configured groups')
                extra['link_risk'] = predict_link_risk([[sources[n] for n in group] for group in groups],
                                                       include_directories(command))
            else:
                extra['link_risk_skipped'] = 'configured groups do not form one partition of all sources'
        progress.enter_step('Writing results')
        progress.finish_display()
        emit({**extra,"configuration":settings,"cache_hits":cache_hits,"preparation_seconds": preparation_wall, "preparation_worker_seconds": sum(p.elapsed_seconds for p in checker.profiles.values()), "index_seconds": fast.index_seconds if fast else 0, "frontend_calls": hybrid.calls if hybrid else 0, "results": results}, args.result_file)
        code=1 if args.compare and any(not r["matches"] for r in results) else 0
        progress.write(f'DONE exit={code}')
        return code
    except (OSError, ValueError, KeyError, PreparationError, VerificationError) as exc:
        if progress:progress.write('ERROR '+str(exc))
        else:print(str(exc), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        if progress:progress.write(f'INTERRUPTED stage={progress.stage} detail={progress.detail}')
        return 130
    except Exception:
        if progress:progress.write('ERROR unexpected failure\n'+traceback.format_exc())
        raise
    finally:
        if progress:progress.close()
        os.chdir(original_directory)


if __name__ == "__main__":
    raise SystemExit(main())
