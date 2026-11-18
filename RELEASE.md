# Release preparation

The tool is currently an experimental alpha. The installable Python package
contains the helper implementation; benchmark source checkouts are not bundled.

Before a release:

1. Run unit tests, differential regressions, and the recorded real-project runs.
2. Record measured partition sizes, false passes, runtime, compiler flags,
   limitations, and whether link/runtime tests were performed.
3. Build a wheel and test the CLI from an isolated environment.
4. Review `LICENSE` and `THIRD_PARTY_NOTICES.md`, then set the version in
   `pyproject.toml` and add release notes.
5. Connect the intended GitHub repository, push the reviewed commits, and let
   the GitHub Actions tests run. Do not describe local tests as remote CI runs.

The MIT license permits commercial distribution and grants recipients rights
including modification and redistribution. A paid offering can sell packaged
binaries, integration, support, or additional features, while respecting these
rights. This repository does not implement payment collection, license keys,
or restrictions on the MIT-covered implementation.

## 0.4.0 range initializer validation

- Linux: 101 passed, one Windows-only skip (102 tests).
- Windows: eight progress tests, six toolchain tests (one GCC-only skip), and eight
  range-initializer tests passed. Both new modes compiled the collision fixture
  with MSVC and produced verified two-group partitions.
- Tests cover eight-way concurrency, nonmonotone results, budget fallback, exact
  source coverage/order, odd-boundary merge cleanup, resume, and rejection auditing.
- [Small C++ comparison](reports/initializer-comparison.md): 24 compatible files
  needed 23 / 5 / 1 additional compiles for greedy / bisect / split, respectively.
  A collision dataset also demonstrates that fewer calls need not mean less wall time.

## 0.3.1 contiguous greedy validation

- Linux: 93 passed, one Windows-only skip (94 tests).
- Windows: eight progress tests, six toolchain tests (one GCC-only skip), and eight
  greedy tests passed. The nine-source MSVC demo used eight simultaneous compilers
  in the greedy phase itself, ending at one group with files=9/9.
- Tests cover serial/parallel equivalence, cutting at AB failure even when ABC
  succeeds, progress updates before later jobs finish, resumed source counts,
  budget exhaustion and eight-way lookahead for a single growing group.
- A real Linux PTY run showed processed/total sources and formed groups without
  normal-output scrolling; actual GCC greedy peak parallelism was eight.

## 0.3.0 greedy initialization validation

- Linux: 90 passed, one Windows-only skip (91 tests).
- Windows: eight progress tests, six toolchain tests (one GCC-only skip), and five
  greedy tests passed. Actual MSVC greedy-only compilation produced two groups
  from three sources, with zero annealing neighbors.
- Tests cover serial/parallel first-fit equivalence despite out-of-order completion,
  budget exhaustion, resumed group merging, rejection auditing, and annealing
  refinement without recompiling the greedy baseline.
- Linux Clang-indexed + GCC verification also exercised greedy initialization,
  annealing and rejection auditing together.

## 0.2.4 progress and rejection-audit validation

- Linux suite: 85 passed, one Windows-only skip (86 tests).
- Windows: eight progress tests, six toolchain tests (one GCC-only skip), and two
  rejection-audit tests passed. The audit tests include an injected heuristic false
  rejection that real Clang compilation disproves, without changing the saved best.
- Native MSVC: audited five rejected groups, confirming five compilation failures;
  all cases retained reasons, diagnostics and source/dependency metadata as JSONL.
- The default 48-source MSVC demo took about 30 seconds (about 20 seconds initial
  verification), with artificial three-second delays and eight workers.
- Linux PTY tests verified bars with no normal-output scrolling, plus visible real
  GCC collision diagnostics in the collision demo.

## 0.2.3 resume and console validation

- Linux: 82 passed, one Windows-only skip (83 tests).
- Windows: seven progress tests, five resume tests, and six toolchain tests passed;
  one GCC-only toolchain test skipped. MSVC reverified two saved groups in two calls.
- Covered source-set/order validation, changed-input failures, further improvement,
  and preventing unverified singleton promotion after a resumed candidate fails.
- A real Linux PTY run confirmed no newline/scroll before the final summary, while
  the file retained compilation diagnostics. Windows tests cover the same rendering
  with a simulated terminal plus actual MSVC compilation with redirected output.

## 0.2.2 summary validation

- Linux suite: 75 passed, one Windows-only test skipped (76 total).
- Windows: four progress tests and six toolchain tests passed (one GCC-only skip).
  Native MSVC produced a verified 3-to-2 summary with 2,000 neighbor attempts,
  five compiles (four pass, one fail), and separate wall/worker timings.
- Tests verify operation totals, final verified snapshots after a failed candidate,
  one-source/zero-neighbor summaries, and provisional versus verified heartbeat labels.

## 0.2.1 progress validation

- Linux suite: 74 passed, one Windows-only test skipped (75 total).
- Windows: four progress/error tests passed; six toolchain tests passed,
  one GCC-only test skipped. Actual MSVC success and collision diagnostics logged.
- Tests cover heartbeat during compilation, clean JSON stdout, persistent initial
  failure diagnostics, partial timeout output, and analysis failure callbacks with
  one and two analysis workers.

## 0.2.0 toolchain validation on 2026-11-17

- Linux unit suite: 70 passed, one Windows-only MSVC test skipped (71 total).
- Native Windows toolchain suite: six passed, one GCC-only test skipped.
- Linux: GCC 13.3.0, compiler-only and Clang-indexed optimization.
- Windows: MSVC 19.44.35215 x64, Python 3.12.10, compiler-only and
  Clang 19.1.5 indexed optimization, with eight workers configured.
- Both platforms produced verified two-group partitions for the three-source
  collision example and reused all three analysis profiles on a second run.
- Native compiler integration tests cover relative include directories, defines,
  standard-library headers, paths containing spaces, and exported-source compilation.
- No automatic MSBuild/.props integration is claimed. Large-project heuristic
  regressions below belong to 0.1.0; the heuristic rules were not changed in 0.2.0.

## 0.1.0 local validation on 2026-11-17

- 63 unit tests passed.
- Synthetic differential suite: 244/268 matched; 24 known false passes, no
  false rejections or infrastructure errors. Its expected exit code is 1.
- OCCT: 339 sources to 7 groups; 1,186 sources to 25 groups. All final groups
  independently compiled successfully. Both experiments used eight workers.
- Bullet final regression: five recorded failures detected and the 97-source
  successful jumbo accepted; all six groups compiled again.
- Final OCCT regression: all 375 recorded failures detected, and all 32
  successful final groups accepted; actual compilation repeated for all 407.
- The installable package CLI was exercised outside the source tree, including
  parallel preparation, optimization, and export of the verified partition.
- This is local validation. GitHub Actions has not been run remotely; the
  repository currently has no configured GitHub remote.
