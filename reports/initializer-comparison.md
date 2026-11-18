# Initializer comparison (small synthetic C++ inputs)

24 C++ files, GCC 13, eight workers, compiler-only mode, no artificial delay.
Both datasets define one static integer and one uniquely named function per file.
The collision dataset repeats the static name every six files. All final groups were compiler-verified.
These small synthetic runs do not establish general performance on real projects.

| Collisions | Method | Final groups | Extra initialization compiles | Initialization wall seconds |
|---|---|---:|---:|---:|
| False | greedy | 1 | 23 | 0.392 |
| False | bisect | 1 | 5 | 0.133 |
| False | split | 1 | 1 | 0.108 |
| True | greedy | 4 | 29 | 0.271 |
| True | bisect | 4 | 26 | 0.491 |
| True | split | 4 | 8 | 0.348 |

Counts and times exclude the initial 24 singleton confirmations. All runs used the same source order and a 200-compile budget.
Adjacent merge cleanup is included in split timings. Fewer calls need not mean less wall time: sequential dependencies and process overhead matter.
