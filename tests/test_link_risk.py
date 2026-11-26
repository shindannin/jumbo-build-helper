import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from jumbo_helper.link_risk import main, predict


class LinkRiskTests(unittest.TestCase):
    def test_prior_header_changes_linkage_only_in_source_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inc = root / "inc"
            inc.mkdir()
            (inc / "decl.h").write_text("namespace cfg { extern const int Limit; }")
            a, b, c = [root / name for name in ("a.cpp", "b.cpp", "c.cpp")]
            a.write_text("#include <decl.h>\n")
            b.write_text("namespace cfg { const int Limit = 10; }")
            c.write_text("namespace cfg { extern const int Limit = 20; }")
            partition = root / "manifest.json"
            partition.write_text(json.dumps({"groups": [[str(a), str(b)], [str(c)]]}))
            output = io.StringIO()
            with patch.object(sys, "argv", ["check", str(partition), "-I", str(inc)]), \
                 patch("subprocess.run", side_effect=AssertionError("compiler invoked")), redirect_stdout(output):
                self.assertEqual(main(), 1)
            collision, = json.loads(output.getvalue())["collisions"]
            self.assertEqual(collision["symbol"], "cfg::Limit")
            self.assertEqual(collision["definitions"][0]["prior_declaration"]["path"], str(inc / "decl.h"))
            self.assertEqual(predict([[b, a], [c]], [inc])["prediction"], "no_match")

            if sys.platform.startswith("linux") and shutil.which("clang++"):
                for first, second, expected in [(a, b, False), (b, a, True)]:
                    jumbo = root / "jumbo.cpp"
                    jumbo.write_text(f'#include "{first.name}"\n#include "{second.name}"\n')
                    status = subprocess.run(["clang++", "-I", inc, "-c", jumbo, "-o", root / "a.o"],
                                            capture_output=True)
                    self.assertEqual(status.returncode, 0, status.stderr)
                    subprocess.run(["clang++", "-c", c, "-o", root / "c.o"], check=True)
                    link = subprocess.run(["clang++", "-r", root / "a.o", root / "c.o", "-o", root / "combined.o"],
                                          capture_output=True)
                    self.assertEqual(link.returncode == 0, expected, link.stderr)

    def test_distinguishes_pointer_and_pointee_const(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / f"{i}.cpp" for i in range(2)]
            for path in paths:
                path.write_text('namespace cfg { const char * Name = "s"; const char * const Local = "s"; }\n'
                                'namespace { int Hidden = 2; }\n'
                                'inline int Shared = 1; static int File = 3; void f(){ int Local = 0; }')
            report = predict([[p] for p in paths])
            self.assertEqual([c["symbol"] for c in report["collisions"]], ["cfg::Name"])
