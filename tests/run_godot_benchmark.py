"""Benchmark Godot C++ compilation database entries with matching compiler flags (Linux)."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]


def compare_builds(out):
    """Compile the original and generated translation units with one queue each."""
    original = []
    jumbo = []
    rows = json.loads((out / "summary.json").read_text())
    if not rows or not all(row["exported"] for row in rows):
        raise ValueError("all batches must pass before comparing builds")
    for row in rows:
        directory = out / str(row["batch"])
        config = json.loads((directory / "config.json").read_text())
        cwd = config["working_directory"]
        compiler = config["compiler"]
        flags = [compiler["executable"], *compiler["flags"], "-Werror=macro-redefined"]
        original.extend((cwd, flags, name) for name in config["sources"])
        export = directory / "export"
        manifest = json.loads((export / "manifest.json").read_text())
        jumbo.extend((cwd, flags, export / name) for name in manifest["build_inputs"])

    timings = {}
    for label, units in (("original", original), ("jumbo", jumbo)):
        with TemporaryDirectory(dir=out) as objects:
            def compile_one(item):
                index, (cwd, flags, source) = item
                subprocess.run([*flags, "-c", source, "-o", Path(objects) / f"{index}.o"],
                               cwd=cwd, check=True, timeout=600)

            started = monotonic()
            with ThreadPoolExecutor(max_workers=8) as pool:
                for index, _ in enumerate(pool.map(compile_one, enumerate(units)), 1):
                    if index % 250 == 0:
                        print(f"{label}: {index}/{len(units)}", flush=True)
            timings[label] = {"units": len(units), "seconds": monotonic() - started}
            print(label, timings[label], flush=True)
            (out / "build-times.json").write_text(json.dumps(timings, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path, help="new output directory")
    parser.add_argument("--compare-existing", action="store_true",
                        help="measure fresh builds from a previous complete benchmark")
    args = parser.parse_args()
    source = args.source.resolve()
    out = args.out.resolve()
    if args.compare_existing:
        compare_builds(out)
        return
    db = json.loads((source / "compile_commands.json").read_text())
    partitions = defaultdict(list)
    for row in db:
        path = Path(row["file"])
        if path.suffix not in {".cpp", ".cc", ".cxx"}:
            continue
        command = shlex.split(row["command"])
        if Path(command[0]).name != "clang++":
            parser.error("expected Clang compile_commands.json from SCons use_llvm=yes")
        index = command.index("-o")
        assert command[index+1] == row["output"]
        del command[index:index+2]
        command.remove(str(path))
        command.remove("-c")
        cwd = Path(row["directory"])
        partitions[cwd, tuple(command)].append(str((cwd / path).resolve(strict=True)))

    if not partitions:
        parser.error("no C++ compilation units in compile_commands.json")
    out.mkdir(parents=True)
    rows = []
    started = monotonic()
    for (cwd, command), paths in partitions.items():
        # Limit simultaneous large translation units on a 16 GiB machine.
        for offset in range(0, len(paths), 48):
            batch = paths[offset:offset+48]
            directory = out / str(len(rows))
            directory.mkdir()
            unit_dir = directory / "export"
            config = {"sources": batch, "working_directory": str(cwd), "timeout_seconds": 600,
                      "compiler": {"kind": "clang", "executable": command[0],
                                   "flags": [*command[1:], "--gcc-install-dir=/usr/lib/gcc/x86_64-linux-gnu/13"]}}
            (directory / "config.json").write_text(json.dumps(config))
            t = monotonic()
            with (directory / "console.log").open("w") as log:
                proc = subprocess.run([sys.executable, "-m", "jumbo_helper", "--optimize", "--compile-only", "--checker", "compiler",
                                       "--initializer", "split", "--jobs", "8", "--search-seconds", "1",
                                       "--config", str(directory / "config.json"), "--output-dir", str(unit_dir),
                                       "--result-file", str(directory / "result.json"), "--log-file", str(directory / "run.log"),
                                       "--failure-log", str(directory / "failures.jsonl")], cwd=ROOT, stdout=log, stderr=log)
            checked = monotonic()
            row = dict(batch=len(rows), files=len(batch), search_s=checked-t, exported=False)
            if proc.returncode == 0:
                result = json.loads((directory / "result.json").read_text())
                assert result["verified"] and sorted(p for g in result["best_groups"] for p in g) == sorted(batch)
                units = json.loads((unit_dir / "manifest.json").read_text())["build_inputs"]

                def compile_unit(name):
                    unit = unit_dir / name
                    subprocess.run([command[0], *config["compiler"]["flags"], "-Werror=macro-redefined",
                                    "-c", unit, "-o", directory / (unit.stem + ".o")], cwd=cwd, check=True)

                with ThreadPoolExecutor(max_workers=8) as pool:
                    list(pool.map(compile_unit, units))
                row.update(exported=True, groups=len(units), compiles=result["compile_calls"],
                           peak=result["peak_active_compiles"], recompile_s=monotonic()-checked)
            rows.append(row)
            (out / "summary.json").write_text(json.dumps(rows, indent=2))
            print(f'{sum(r["files"] for r in rows)} files, {monotonic()-started:.1f}s', row, flush=True)
    print(f"Total search {sum(r['search_s'] for r in rows):.1f}s, "
          f"recompile {sum(r.get('recompile_s', 0) for r in rows):.1f}s")
    if not all(r["exported"] for r in rows):
        raise SystemExit("some batches failed; see per-batch logs")


if __name__ == "__main__":
    main()
