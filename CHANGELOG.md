# Changelog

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
