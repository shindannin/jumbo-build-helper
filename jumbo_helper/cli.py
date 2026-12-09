"""Command-line options and mode compatibility checks."""
import argparse
from datetime import datetime
import os
from pathlib import Path
import sys


DEFAULT_CONFIG = Path('jumbo_config.json')
DEFAULT_JOBS = 8


def parse_args(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    detailed = "--help-all" in argv
    parser = argparse.ArgumentParser(
        prog="jumbo-build-helper",
        description=f"Group C++ files using split and the configured compiler with up to {DEFAULT_JOBS} parallel jobs. Annealing defaults to off. "
                    "Build the static library and its EXE/DLL consumer and repair duplicate symbols.",
        epilog="For real linking, set final_build.project and final_build.consumer in CONFIG. "
               "Use --help-all for search tuning, diagnostics and the existing --config FILE interface.")
    parser.add_argument("--help-all", action="help", help="show every option and its purpose")
    parser.add_argument("project_file", nargs="?", type=Path, metavar="CONFIG",
                        help=f"project JSON (default: {DEFAULT_CONFIG} in the current directory)")

    def advanced_group(title):
        group = parser.add_argument_group(title)

        def add(*flags, **kwargs):
            if not detailed:
                kwargs["help"] = argparse.SUPPRESS
            return group.add_argument(*flags, **kwargs)

        return add

    add = parser.add_argument_group("Common options").add_argument
    add("--compile-only", action="store_true",
        help="stop after group compilation (final_build is optional)")
    add("--jobs", type=int, default=DEFAULT_JOBS, metavar="N", help="parallel compiler jobs (default: %(default)s)")
    add('--resume', type=Path, metavar="FILE", help='start from the groups in a saved result or manifest')
    add('--run-dir', type=Path, metavar="DIR", help='new folder for jumbo/, result.json and run.log (default: unique folder under out/)')
    add('--print-config', action='store_true', help='show resolved settings, output paths and steps before building')

    add = advanced_group("Search and verification")
    add('--checker', choices=['indexed','compiler'], help='use the configured compiler (normal run) or prepare the Clang index with indexed')
    add('--initializer', choices=['single','greedy','bisect','split'], help='initial grouping (normal run: split for new runs, single for resume)')
    add('--anneal', choices=['on','off'], help='enable simulated annealing after initialization (normal run: off)')
    add("--search-seconds", type=float, default=30, help="annealing time in seconds (default: %(default)s)")
    add('--initial-check',choices=['auto','on','off'],default='auto',help='auto skips upfront checks for compiler-only split without resume; on restores them')
    add("--seed", type=int, default=0, help="annealing random seed (default: %(default)s)")
    add("--iterations", type=int, default=20000, help="maximum annealing iterations (default: %(default)s)")
    add('--start-temperature', type=float, default=1.442695, help="initial annealing temperature (default: %(default)s)")
    add('--end-temperature', type=float, default=0.02, help="final annealing temperature (default: %(default)s)")

    add = advanced_group("Compiler and analysis")
    add('--compiler', choices=['clang','gcc','msvc'], help='select a compiler preset')
    add('--compiler-executable', help='override compiler executable path')
    add('--compiler-arg', action='append', default=[], help='extra compiler argument; use --compiler-arg=-O2')
    add('--macro-redefinition',choices=['error','default'],help='preset macro redefinition policy; default disables automatic promotion (MSVC/Clang default: error)')
    add('--warnings-as-errors',action=argparse.BooleanOptionalAction,default=None,help='promote all enabled compiler warnings with /WX or -Werror (presets only)')
    add('--analyzer-executable', help='override the Clang analysis executable')
    add('--analyzer-arg', action='append', default=[], help='extra analysis argument; use --analyzer-arg=-Iinclude')
    add("--prepare-contexts", action="store_true", help="precheck individual sources under incoming macro and packing settings before fast indexed evaluation")
    add("--analysis-jobs", type=int, default=1, help="parallel initial Clang analyses (default: %(default)s)")
    add('--profile-cache', type=Path, help='reuse validated Clang preparation profiles')
    add('--working-directory', type=Path, help='compiler working directory; CLI path is relative to caller')
    add('--timeout', type=float, help='seconds per analysis or compile process (config default: 60)')

    add = advanced_group("Progress and diagnostics")
    add("--output-dir", type=Path, help="override the new directory for verified jumbo files and manifest")
    add('--result-file', type=Path, help='write result JSON to this file (normal run: result.json inside the run directory)')
    add('--log-file', type=Path, help='append progress and full compiler diagnostics (default: run.log in the run directory, otherwise out/run.log)')
    add('--progress-interval', type=float, default=10, help='heartbeat interval in seconds (default: 10)')
    add('--console', choices=['auto','live','scroll'], default='auto', help='auto/live: one-line status on a terminal; scroll: detailed console log (files always keep full logs)')
    add("--failure-log", type=Path, help="write false passes to false-passes.jsonl (default folder: run directory, otherwise out/)")
    add('--explain-conflicts', action='store_true',
                        help='include source lines and final group indices for failed combinations in optimization JSON')
    add('--audit-rejections',type=int,default=0,metavar='N',help='sample up to N distinct heuristic-rejected groups and compile them after search (additional diagnostic compiles)')
    add('--audit-log',type=Path,help='write sampled and checked cases to rejection-audit.jsonl (default folder: run directory, otherwise out/)')

    add = advanced_group("Final build and link verification")
    add('--standalone', action='append', default=[], metavar='SOURCE',
                        help='compile this configured source directly and keep it out of jumbo files (repeatable)')
    add('--repair-link-risk', action='store_true', help='screen and repair cross-group symbol risks after optimization')
    add('--link-log', type=Path, metavar='BUILD_LOG',
        help='locate standalone definitions using this linker log and its matching --resume partition; implies link repair')
    add('--final-build', action='store_true', help='verify the configured VC++ library and consumer without automatic repair')
    add('--repair-link', action='store_true', help='try a wider range of duplicate-symbol repairs and link prospective annealing bests')

    add('--repair-link-fast', action='store_true',
        help='default for --optimize: verify the final partition, reuse consumer objects and stop at the first link-valid repair')

    add = advanced_group("Configured-group checks and compatibility")
    add("--config", type=Path, metavar="FILE", help="check configured groups with the original interface. Its --optimize defaults to indexed, single and annealing on")
    add("--optimize", action="store_true", help="optimize with the flag-based interface (automatic in a normal run)")
    add("--compare", action="store_true", help="also compile each group and report agreement")
    add("--hybrid", action="store_true", help="resolve unknown groups with frontend analysis (starts compiler)")
    add("--conservative", action="store_true", help="legacy checker with unknown results")
    add("--fast", action="store_true", help="compatibility flag: fast scoring is already the default after Clang preparation")

    args = parser.parse_args(argv)
    if args.config is not None and args.project_file is not None:
        parser.error('supply the config path once, as CONFIG or --config FILE')
    positional = args.config is None
    args.config = args.config or args.project_file or DEFAULT_CONFIG
    if positional and not (args.compare or args.hybrid or args.conservative or args.fast):
        args.optimize = True
    normal_run = positional and args.optimize
    args.checker = args.checker or ('compiler' if normal_run else 'indexed')
    args.initializer = args.initializer or ('split' if normal_run and not args.resume else 'single')
    args.anneal = args.anneal or ('off' if normal_run else 'on')
    if normal_run and args.run_dir is None:
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        args.run_dir = Path('out') / f'run-{stamp}-{os.getpid()}'
    if args.run_dir is not None:
        if not args.optimize:
            parser.error('--run-dir requires an optimization run')
        args.output_dir = args.output_dir or args.run_dir/'jumbo'
    log_dir = args.run_dir or Path('out')
    args.log_file = args.log_file or log_dir/'run.log'
    args.failure_log = args.failure_log or log_dir/'false-passes.jsonl'
    args.audit_log = args.audit_log or log_dir/'rejection-audit.jsonl'
    if args.link_log and not args.resume:
        parser.error('--link-log requires --resume with the partition that produced the log')
    if args.compile_only:
        if args.final_build or args.repair_link or args.repair_link_fast or args.link_log:
            parser.error('--compile-only conflicts with --final-build, --repair-link, --repair-link-fast and --link-log')
        if not (args.optimize or args.print_config):
            parser.error('--compile-only requires --optimize or --print-config')
    elif not args.repair_link and (args.link_log or (args.optimize and not args.final_build)):
        args.repair_link_fast = True
    if args.repair_link_fast:
        args.repair_link = True
    if (args.final_build or args.repair_link or args.standalone) and not (args.optimize or args.print_config):
        parser.error('final build and standalone options require --optimize')
    if args.repair_link_risk and not args.optimize:
        parser.error('--repair-link-risk requires --optimize')
    if args.explain_conflicts and not args.optimize:
        parser.error('--explain-conflicts requires --optimize')
    if not args.optimize and (args.initializer!='single' or args.anneal!='on' or args.initial_check!='auto'):
        parser.error('--initializer and --anneal require --optimize')
    if sum([args.fast, args.hybrid, args.conservative]) > 1:
        parser.error("choose one of --fast, --hybrid, --conservative")
    if args.optimize and (args.hybrid or args.conservative):
        parser.error("optimization uses the fast checker")
    if args.prepare_contexts and (args.checker != 'indexed' or args.hybrid or args.conservative):
        parser.error('--prepare-contexts requires the indexed fast checker')
    if args.checker=='compiler' and (args.compare or args.fast or args.hybrid or args.conservative or not(args.optimize or args.print_config)):
        parser.error('--checker compiler requires --optimize (or --print-config) and no other checker mode')
    if args.output_dir and not args.optimize:
        parser.error("--output-dir requires --optimize")
    if args.resume and not args.optimize:
        parser.error('--resume requires --optimize')
    if args.audit_rejections<0 or (args.audit_rejections and (not args.optimize or args.checker!='indexed')):
        parser.error('--audit-rejections must be nonnegative and requires --optimize --checker indexed')
    if args.compare and args.optimize and not args.print_config:
        print("warning: --compare only compares configured groups outside --optimize; ignoring --compare", file=sys.stderr)
    return args
