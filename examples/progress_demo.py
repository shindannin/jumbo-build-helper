"""Slow real-compilation demo for inspecting the console, not benchmarking."""
import argparse
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import time


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compiler',choices=['msvc','gcc','clang'],default='msvc')
    parser.add_argument('--compiler-executable')
    parser.add_argument('--delay',type=float,default=3,help='artificial delay per compilation, seconds')
    parser.add_argument('--files',type=int,default=48)
    parser.add_argument('--jobs',type=int,default=8)
    parser.add_argument('--search-seconds',type=float,default=8)
    parser.add_argument('--console',choices=['auto','live','scroll'],default='auto')
    parser.add_argument('--initializer',choices=['single','greedy','bisect','split'],default='single')
    parser.add_argument('--anneal',choices=['on','off'],default='on')
    parser.add_argument('--output-root',type=Path,default=Path('out/progress-demo'))
    parser.add_argument('--collision',action='store_true',help='include real collisions to inspect error display')
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    parser.add_argument('command',nargs=argparse.REMAINDER,help=argparse.SUPPRESS)
    args=parser.parse_args()
    if not math.isfinite(args.delay) or args.delay<0:parser.error('--delay must be finite and nonnegative')
    if args.worker:
        command=args.command[1:] if args.command[:1]==['--'] else args.command
        if not command:parser.error('missing worker command')
        time.sleep(args.delay)
        return subprocess.run(command).returncode
    if args.files<2 or args.jobs<1:parser.error('files >= 2 and jobs >= 1 required')
    if not math.isfinite(args.search_seconds) or args.search_seconds<=0:parser.error('search seconds must be positive')
    root=Path(__file__).resolve().parents[1]
    sys.path.insert(0,str(root))
    from jumbo_helper.config import compiler_command
    from jumbo_helper.__main__ import main as run
    binary=args.compiler_executable or {'msvc':'cl.exe','gcc':'g++','clang':'clang++'}[args.compiler]
    if not shutil.which(binary):parser.error(f'compiler not found: {binary}; use the VS developer prompt or --compiler-executable')
    output=(args.output_root/time.strftime('%Y%m%d-%H%M%S')/str(time.time_ns())).resolve()
    output.mkdir(parents=True)
    for i in range(args.files):
        symbol=f'value_{i%6 if args.collision else i}'
        (output/f'{i:03}.cpp').write_text(f'static int {symbol}={i};\nint demo_{i}(){{return {symbol};}}\n',encoding='utf-8')
    flags=['/std:c++17','/utf-8'] if args.compiler=='msvc' else ['-std=c++17']
    command=compiler_command({'kind':args.compiler,'executable':binary,'flags':flags})
    wrapper=[sys.executable,str(Path(__file__).resolve()),'--worker','--delay',str(args.delay),'--',*command]
    config=output/'config.json'
    config.write_text(json.dumps({'sources':[f'{i:03}.cpp' for i in range(args.files)],'compiler':wrapper,
                                  'working_directory':'.','timeout_seconds':args.delay+60}),encoding='utf-8')
    print(f'DEMO: {args.files} files, {args.jobs} workers, {args.delay:g}s artificial delay per compile.',flush=True)
    if args.initializer=='split':
        print('Upfront checks are skipped; start by compiling up to --jobs ranges in parallel. Not a performance measurement.',flush=True)
    else:
        print(f'Initial verification alone takes at least {math.ceil(args.files/args.jobs)*args.delay:g}s. Not a performance measurement.',flush=True)
    print(f'Log: {output/"run.log"}\nResult: {output/"result.json"}',flush=True)
    sys.argv=['jumbo_helper','--config',str(config),'--checker','compiler','--optimize','--compile-only','--jobs',str(args.jobs),
              '--initializer',args.initializer,'--anneal',args.anneal,
              '--search-seconds',str(args.search_seconds),'--iterations','1000000000',
              '--console',args.console,'--progress-interval','1',
              '--result-file',str(output/'result.json'),'--log-file',str(output/'run.log')]
    return run()


if __name__=='__main__':raise SystemExit(main())
