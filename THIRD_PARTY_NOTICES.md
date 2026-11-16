# Third-party materials

The Jumbo Build Helper implementation is MIT-licensed; third-party source code
and source snapshots retain their original licenses.

- Bullet Physics 3.25 (`2c204c49e56ed15ec5fcfa71d199ab6d6570b3f5`):
  https://github.com/bulletphysics/bullet3 . The recorded counterexamples in
  `reports/bullet-false-passes.jsonl.gz` contain unmodified Bullet source texts
  with their copyright notices. See `licenses/Bullet-zlib.txt`. Individual
  GIMPACT files also offer LGPL/BSD/zlib licensing; their original notices are
  retained in the snapshots. This project uses the zlib option.
- Open CASCADE Technology 7.8.1 (`bd2a789f15235755ce4d1a3b07379a2e062fdc2e`):
  https://github.com/Open-Cascade-SAS/OCCT . Downloaded independently for
  experiments; upstream source is not part of the Python package. OCCT uses
  LGPL 2.1 with its additional exception. Experimental diagnostics and paths
  identify the original project and version. Reports include compiler diagnostic
  excerpts; see `licenses/OCCT-LGPL-2.1.txt` and `licenses/OCCT-exception.txt`.
  The compact regression dataset omits full upstream source snapshots.
- Earlier experiments use Ninja, yaml-cpp, fmt, and jsoncpp. Their upstream
  checkouts live in ignored directories; the reports identify pinned versions.
  Preserve upstream license notices when redistributing those checkouts.

Clang and the selected object compiler are external executables, not bundled.
