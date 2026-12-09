# Changelog

## 0.11.1 — link repair for same-named source files

- Resolve standalone archive members from MSBuild's evaluated compiler outputs and librarian inputs. This handles a definition restored from a numbered jumbo alongside an excluded source with the same filename.
- Give same-named standalone sources distinct default object filenames. Explicitly named objects keep their project settings. The repaired library still has to pass its consumer link.

## 0.11.0 — shorter command line

- Run `jumbo-build-helper` with a local `jumbo_config.json`, or pass a config path directly. A fresh run uses compiler verification, split initialization, eight parallel jobs and final link repair. Annealing is opt-in.
- Each run saves its jumbo files, result and logs together. Set `--run-dir DIR` to name the new directory. `--print-config` shows the planned settings and destinations.
- Use `--help` for common options and `--help-all` for the existing flag-based `--config FILE` interface and its defaults.

## 0.10.0 — link verification and repair by default

- An ordinary `--optimize` run builds the configured static library and its EXE/DLL consumer. A duplicate-symbol failure starts a numbered repair step before export.
- Set `final_build.project` and `final_build.consumer` in the config. Existing compile-only workflows can use `--compile-only`. The VC++ example includes both projects.

## 0.7.0 — final VC++ library and consumer verification

- Rebuild the selected VC++ static library and link its designated consumer with generated MSBuild targets.
- Pin original source files for standalone compilation and preserve them on resume.
- Repair duplicate-symbol failures by trying original source files, then verified adjacent recombinations.


## 0.6.3 — classify original compiler fixtures

- Extend compile diagnostic codes through C113 and document both orders of all 134 synthetic cases for Clang, GCC and MSVC.

## 0.6.2 — compile and link diagnostic codes

- Classify failed compiles in progress logs and result JSON, and annotate saved linker logs for duplicate definitions.

## 0.6.1 — explain failed jumbo combinations

- Add optional diagnostic source lines, observed singleton results and final group assignments to optimization JSON.

## 0.6.0 — compiler warning policies

- Treat macro redefinition as an error by default in MSVC and Clang presets;
  allow opting out with --macro-redefinition default.
- Add --warnings-as-errors / --no-warnings-as-errors for preset compilers.
- Record requested warning policies and explain configured-compilation-only verification.
- Keep custom command arrays explicit; do not infer warnings from diagnostic text.
- Add native compiler tests for warning-only macro collisions and strict partitions.

## 0.5.3 — distribution refresh

- Include the current/maximum compile worker display in the wheel distribution.
- Build the distribution from runtime sources and package metadata only; exclude
  experiment reports, local logs, and Git history.

## 0.5.2 — continuous cleanup scheduling and progress

- Refill free compilation slots during adjacent-merge sweeps without batch barriers.
- Preserve deterministic merge application order and cached verification.
- Show cleanup round/pass, pair progress, and cumulative merges in the console
  and heartbeat log; retain cleanup counters in result JSON.

## 0.5.1 — parallel split startup and isolated MSVC PDBs

- Start split with up to one contiguous range per worker, then subdivide failures
  and verify adjacent merges.
- Isolate compiler PDB paths for detected custom cl/clang-cl commands, including
  overrides from response files and the _CL_ environment variable.
- Keep working directories unchanged so relative include paths still work.

## 0.5.0 — remove compile budgets and skip redundant upfront checks

- Remove the CLI --max-compiles option and Python max_compiles argument.
  Initialization runs to completion; annealing retains time/iteration limits.
  Compile statistics, per-process timeouts and worker limits remain available.
- Start directly with whole-range compilation by default for compiler-only split
  without resume; `--initial-check on` restores upfront verification.
- Report partial, unchecked and failed groups if initialization cannot complete;
  return exit code 2, skip annealing/export, and never claim a verified best.
- Record actual initial compile counts separately from conceptual initial groups.

## 0.4.0 — bisect and split initializers

- Add exponential endpoint probing and parallel interval refinement (`bisect`).
- Add recursive failing-range subdivision with parallel adjacent merge cleanup (`split`).
- Preserve verified fallbacks on budget exhaustion and share cached checks with annealing.
- Report initialization counts and timing consistently across all methods.

## 0.3.1 — contiguous greedy partitions and parallel lookahead

- Change greedy initialization to cut at the first failed extension and start the
  next group at that file; never revisit earlier groups.
- Verify consecutive extensions in parallel, but ignore later speculative results
  after the first failure, even if a longer extension compiled successfully.
- Display processed/total source counts, formed groups, active compiles and measured
  greedy peak parallelism; expose greedy mode in the slow console demo.

## 0.3.0 — parallel ordered greedy initialization

- Add `--initializer greedy` for ordered first-fit merging with bounded parallel checks.
- Add `--anneal on|off` to optionally refine the greedy result with simulated annealing.
- Share verification results and compile budgets across initialization and annealing.
- Report greedy progress, merges, rejection counts, compile calls and wall time separately.

## 0.2.4 — progress bars, slow console demo, and false-rejection auditing

- Show phase-specific progress bars with independent live refresh.
- Display failed compilation/analysis diagnostics immediately in live mode while
  keeping normal details in the log file.
- Add a slow real-compilation demo with optional collision cases for UI inspection.
- Add opt-in `--audit-rejections N` to collect heuristic rejections and check them
  with bounded extra compilation after search; save reasons and diagnostics as JSONL.

## 0.2.3 — restart from a previous best and live console status

- Add `--resume RESULT.json` to start a new annealing run from saved best groups.
- Validate exact source coverage and recompile the initial partition with current settings.
- Preserve file order and report resumed initial counts; reject failed initial partitions.
- Prevent repair logic from promoting unverified singletons when resuming grouped inputs.
- Keep full logs on disk while updating one status line in interactive consoles;
  add `--console auto|live|scroll` with plain-log fallback for redirected output.

## 0.2.2 — annealing progress and run summaries

- Display initial, provisional current, and verified best group counts.
- Summarize annealing settings, neighbor attempts by operation, acceptance and
  rejection counts, compiler results, cache hits, and timing after optimization.
- Add initial/final-current counts, per-operation attempts, and CLI run time to JSON.

## 0.2.1 — progress and failure diagnostics

- Flush analysis and compilation progress to stderr and an append-only UTF-8 log.
- Show periodic heartbeats while preparing, compiling, or searching.
- Report source lists, success/failure, elapsed time, and full compiler diagnostics.
- Preserve initial verification failures and partial timeout diagnostics.
- Add `--log-file` and `--progress-interval`; keep stdout JSON separate.

## 0.2.0 — compiler selection and command-line usability

- Add GCC, MSVC, and Clang compiler presets with explicit flag arrays.
- Allow optimization without installing Clang using `--checker compiler`.
- Isolate MSVC object and compiler-PDB outputs for parallel jobs.
- Add working-directory, timeout, temperature, profile-cache, resolved-config,
  result-file, and compiler/analyzer override options.
- Parse Windows paths and escaped filenames in Clang dependency output.
- Document evaluated build flags and the limits of `.props`, `.vcxproj`, PCH,
  per-source settings, generated headers, and external build wrappers.

## 0.1.0 — experimental alpha

- Minimize the number of C++ jumbo translation units with simulated annealing.
  The objective is group count; compiler failures are invalid solutions.
- Prepare individual sources with Clang in parallel and evaluate candidates
  using an in-memory index without launching a compiler.
- Verify prospective improvements asynchronously with an externally supplied
  compiler command, using up to eight workers by default.
- Keep verified groups when another group fails. Repair the provisional search
  state locally, while returning only a fully compiler-verified partition.
- Save false-pass diagnostics, source order, compiler arguments, source text,
  and dependency hashes for regression work.
- Cache preparation profiles with input and compiler identity checks.
- Export verified partitions as ordered jumbo source files and a manifest.
- Include reproducible Bullet, Ninja, and Open CASCADE experiments, synthetic
  differential cases, and recorded real-code counterexamples.
- Package the implementation under the MIT license. Third-party benchmark
  material retains its own notices and licenses.

The checker is approximate. It does not prove C++ validity, preservation of
runtime behavior, or improved total build time. The tool does not yet import
`compile_commands.json`, combine differing per-source flags, or perform link
and runtime validation. See the measured reports and README for the tested
conditions and remaining false predictions.
