# Development

Use Python 3.10+ and a Clang installation with working C++ standard headers.
The compiler is an external process; no Python runtime dependencies are required.

```sh
python3 -m unittest discover -s tests -p 'test_*.py'
python3 -m pip wheel --no-build-isolation --no-deps . -w out/dist
```

Changes to the fast checker should include a small C++ differential case that
compares its answer with real compilation. Retain source order and compiler
flags when reporting a false pass. Replay recorded counterexamples before
claiming a precision improvement. A heuristic pass is never proof of validity.

Search must minimize only the count of nonempty groups. Do not add weighted
conflict penalties. Return only a partition whose every group compiled
successfully. Compiler errors/timeouts are operational failures, not evidence
of a C++ name collision. Keep external project revisions and input selection
explicit in experiment reports; do not edit upstream sources to improve results.

Use at most eight compilation/analysis workers on the experiment machine.
Run the large benchmark scripts sequentially to avoid oversubscription.
External source trees, object files, profiles, and raw local output are ignored.
When publishing a source-containing counterexample, retain upstream notices.
