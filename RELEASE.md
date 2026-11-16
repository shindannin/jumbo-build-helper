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

## Local validation on 2026-11-17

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
