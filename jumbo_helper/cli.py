"""Command-line options and mode compatibility checks."""
import argparse
from pathlib import Path
import sys


def parse_args(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    detailed = "--help-all" in argv
    parser = argparse.ArgumentParser(description="Optimize C++ jumbo groups with GCC, MSVC, or Clang verification.")
    parser.add_argument("--help-all", action="help", help="show all compiler, search and diagnostic options")

    def advanced_group(title):
        group = parser.add_argument_group(title)

        def add(*flags, **kwargs):
            if not detailed:
                kwargs["help"] = argparse.SUPPRESS
            return group.add_argument(*flags, **kwargs)

        return add

    add = parser.add_argument_group("Common options").add_argument
    add("--config", type=Path, required=True, help="JSON analyzer/compiler argv; paths resolved from this file")
    add("--optimize", action="store_true",
        help="optimize groups, verify the library and consumer link, and repair duplicate symbols (requires final_build.project and final_build.consumer)")
    add("--compile-only", action="store_true",
        help="verify groups with the configured compiler and skip the final library and consumer build")
    add('--checker', choices=['indexed','compiler'], default='indexed', help='indexed: Clang preparation and fast checks; compiler: no Clang, real verification only')
    add('--initializer',choices=['single','greedy','bisect','split'],default='single',help='initial partition: unchanged, contiguous greedy, exponential/binary probes, or recursive split and adjacent merges')
    add('--anneal',choices=['on','off'],default='on',help='run simulated annealing after initialization (default: on)')
    add("--search-seconds", type=float, default=30, help="annealing time in seconds (default: 30)")
    add("--jobs", type=int, default=8, help="parallel verification compilers")
    add('--resume', type=Path, help='restart from a saved result or jumbo manifest; recompile initial groups')
    add("--output-dir", type=Path, help="write verified jumbo files and manifest into a new directory")
    add('--result-file', type=Path, help='write JSON to this file instead of stdout; create parent directories')

    add = advanced_group("Compiler and analysis")
    add('--compiler', choices=['clang','gcc','msvc'], help='select a compiler preset')
    add('--compiler-executable', help='override compiler executable path')
    add('--compiler-arg', action='append', default=[], help='extra compiler argument; use --compiler-arg=-O2')
    add('--macro-redefinition',choices=['error','default'],help='preset macro redefinition policy; default disables automatic promotion (MSVC/Clang default: error)')
    add('--warnings-as-errors',action=argparse.BooleanOptionalAction,default=None,help='promote all enabled compiler warnings with /WX or -Werror (presets only)')
    add('--analyzer-executable', help='override the Clang analysis executable')
    add('--analyzer-arg', action='append', default=[], help='extra analysis argument; use --analyzer-arg=-Iinclude')
    add("--prepare-contexts", action="store_true", help="precheck individual sources under incoming macro and packing settings before fast indexed evaluation")
    add("--analysis-jobs", type=int, default=1, help="parallel initial Clang analyses")
    add('--profile-cache', type=Path, help='reuse validated Clang preparation profiles')
    add('--working-directory', type=Path, help='compiler working directory; CLI path is relative to caller')
    add('--timeout', type=float, help='seconds per analysis or compile process (config default: 60)')
    add('--print-config', action='store_true', help='print resolved settings without launching a compiler')

    add = advanced_group("Search tuning")
    add('--initial-check',choices=['auto','on','off'],default='auto',help='auto skips upfront checks for compiler-only split without resume; on restores them')
    add("--seed", type=int, default=0)
    add("--iterations", type=int, default=20000)
    add('--start-temperature', type=float, default=1.442695)
    add('--end-temperature', type=float, default=0.02)

    add = advanced_group("Progress and diagnostics")
    add('--log-file', type=Path, default=Path('out/run.log'), help='append progress and full compiler diagnostics as UTF-8 (default: out/run.log)')
    add('--progress-interval', type=float, default=10, help='heartbeat interval in seconds (default: 10)')
    add('--console', choices=['auto','live','scroll'], default='auto', help='auto/live: one-line status on a terminal; scroll: detailed console log (files always keep full logs)')
    add("--failure-log", type=Path, default=Path("out/false-passes.jsonl"))
    add('--explain-conflicts', action='store_true',
                        help='include source lines and final group indices for failed combinations in optimization JSON')
    add('--audit-rejections',type=int,default=0,metavar='N',help='sample up to N distinct heuristic-rejected groups and compile them after search (additional diagnostic compiles)')
    add('--audit-log',type=Path,default=Path('out/rejection-audit.jsonl'),help='append sampled and checked rejection cases as JSONL')

    add = advanced_group("Final build and link verification")
    add('--standalone', action='append', default=[], metavar='SOURCE',
                        help='compile this configured source directly and keep it out of jumbo files (repeatable)')
    add('--repair-link-risk', action='store_true', help='screen and repair cross-group symbol risks after optimization')
    add('--link-log', type=Path, metavar='BUILD_LOG',
        help='locate standalone definitions using this linker log and its matching --resume partition; implies link repair')
    add('--final-build', action='store_true', help='verify the configured VC++ library and consumer without automatic repair')
    add('--repair-link', action='store_true', help='verify final build and retry duplicate-symbol failures with original sources')

    add('--repair-link-fast', action='store_true',
        help='default for --optimize: verify the final partition, reuse consumer objects and stop at the first link-valid repair')

    add = advanced_group("Configured-group checks and compatibility")
    add("--compare", action="store_true", help="also compile each group and report agreement")
    add("--hybrid", action="store_true", help="resolve unknown groups with frontend analysis (starts compiler)")
    add("--conservative", action="store_true", help="legacy checker with unknown results")
    add("--fast", action="store_true", help="compatibility flag: fast scoring is already the default after Clang preparation")

    args = parser.parse_args(argv)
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
