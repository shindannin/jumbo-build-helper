from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys
import time

from .checker import Checker, PreparationError
from .compiler import compile_group
from .hybrid import HybridChecker
from .fast import FastChecker
from .anneal import VerificationError
from .async_anneal import optimize_async
from .export import export_partition


def main() -> int:
    parser = argparse.ArgumentParser(description="Predict jumbo compatibility from prepared Clang declaration profiles.")
    parser.add_argument("--config", type=Path, required=True, help="JSON analyzer/compiler argv; paths resolved from this file")
    parser.add_argument("--compare", action="store_true", help="also compile each group and report agreement")
    parser.add_argument("--hybrid", action="store_true", help="resolve unknown groups with frontend analysis (starts compiler)")
    parser.add_argument("--fast", action="store_true", help="compiler-free approximate risk scoring")
    parser.add_argument("--conservative", action="store_true", help="legacy checker with unknown results")
    parser.add_argument("--optimize", action="store_true", help="anneal group count; verify improvements with configured compiler")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--iterations", type=int, default=20000)
    parser.add_argument("--search-seconds", type=float, default=30)
    parser.add_argument("--max-compiles", type=int, default=100)
    parser.add_argument("--jobs", type=int, default=8, help="parallel verification compilers")
    parser.add_argument("--analysis-jobs", type=int, default=1, help="parallel initial Clang analyses")
    parser.add_argument("--failure-log", type=Path, default=Path("out/false-passes.jsonl"))
    parser.add_argument("--output-dir", type=Path, help="write verified jumbo files and manifest into a new directory")
    args = parser.parse_args()
    if sum([args.fast, args.hybrid, args.conservative]) > 1:
        parser.error("choose one of --fast, --hybrid, --conservative")
    if args.optimize and (args.hybrid or args.conservative):
        parser.error("optimization uses the fast checker")
    if args.output_dir and not args.optimize:
        parser.error("--output-dir requires --optimize")
    try:
        if args.output_dir and args.output_dir.exists():
            raise ValueError('output directory already exists: '+str(args.output_dir))
        config = json.loads(args.config.read_text())
        base = args.config.resolve().parent
        sources = {name: (base / name).resolve() for name in config["sources"]}
        groups = config.get("groups", [config["sources"]])
        timeout = config.get("timeout_seconds", 60)
        # Resolve explicitly supplied include paths in the argv from the caller's
        # working directory, just as a direct subprocess invocation would.
        checker = Checker(config["analyzer"], timeout=timeout)
        preparation_started = time.perf_counter()
        checker.prepare(list(sources.values()), workers=args.analysis_jobs)
        preparation_wall = time.perf_counter() - preparation_started
        hybrid = HybridChecker(checker, config.get("frontend")) if args.hybrid else None
        fast = FastChecker(checker) if not args.hybrid and not args.conservative else None
        if args.optimize:
            result = optimize_async(list(sources.values()), fast, config["compiler"], seed=args.seed,
                              iterations=args.iterations, seconds=args.search_seconds,
                              max_compiles=args.max_compiles, compile_timeout=timeout,
                              workers=args.jobs, failure_log=args.failure_log)
            result["preparation_seconds"] = preparation_wall
            result["preparation_worker_seconds"] = sum(p.elapsed_seconds for p in checker.profiles.values())
            result["index_seconds"] = fast.index_seconds
            if args.output_dir:
                result['jumbo_files']=[str(p) for p in export_partition(result,args.output_dir,config['compiler'])]
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        results = []
        for group in groups:
            paths = [sources[name] for name in group]
            row = {"sources": group, "prediction": asdict(fast.check(paths) if fast else hybrid.check(paths) if hybrid else checker.check(paths))}
            if args.compare:
                actual = compile_group(paths, config["compiler"], timeout)
                row["compiler"] = asdict(actual)
                row["matches"] = row["prediction"]["status"] == actual.status and actual.status in {"pass", "fail"}
            results.append(row)
        print(json.dumps({"preparation_seconds": preparation_wall, "preparation_worker_seconds": sum(p.elapsed_seconds for p in checker.profiles.values()), "index_seconds": fast.index_seconds if fast else 0, "frontend_calls": hybrid.calls if hybrid else 0, "results": results}, indent=2, ensure_ascii=False))
        return 1 if args.compare and any(not r["matches"] for r in results) else 0
    except (OSError, ValueError, KeyError, PreparationError, VerificationError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
