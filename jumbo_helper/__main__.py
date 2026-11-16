from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

from .checker import Checker, PreparationError
from .compiler import compile_group
from .hybrid import HybridChecker


def main() -> int:
    parser = argparse.ArgumentParser(description="Predict jumbo compatibility from prepared Clang declaration profiles.")
    parser.add_argument("--config", type=Path, required=True, help="JSON analyzer/compiler argv; paths resolved from this file")
    parser.add_argument("--compare", action="store_true", help="also compile each group and report agreement")
    parser.add_argument("--hybrid", action="store_true", help="resolve unknown groups with frontend analysis (starts compiler)")
    args = parser.parse_args()
    try:
        config = json.loads(args.config.read_text())
        base = args.config.resolve().parent
        sources = {name: (base / name).resolve() for name in config["sources"]}
        groups = config.get("groups", [config["sources"]])
        timeout = config.get("timeout_seconds", 60)
        # Resolve explicitly supplied include paths in the argv from the caller's
        # working directory, just as a direct subprocess invocation would.
        checker = Checker(config["analyzer"], timeout=timeout)
        checker.prepare(list(sources.values()))
        hybrid = HybridChecker(checker, config.get("frontend")) if args.hybrid else None
        results = []
        for group in groups:
            paths = [sources[name] for name in group]
            row = {"sources": group, "prediction": asdict(hybrid.check(paths) if hybrid else checker.check(paths))}
            if args.compare:
                actual = compile_group(paths, config["compiler"], timeout)
                row["compiler"] = asdict(actual)
                row["matches"] = row["prediction"]["status"] == actual.status and actual.status in {"pass", "fail"}
            results.append(row)
        print(json.dumps({"preparation_seconds": sum(p.elapsed_seconds for p in checker.profiles.values()), "frontend_calls": hybrid.calls if hybrid else 0, "results": results}, indent=2, ensure_ascii=False))
        return 1 if args.compare and any(not r["matches"] for r in results) else 0
    except (OSError, ValueError, KeyError, PreparationError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
