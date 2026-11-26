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
                                'inline int Shared = 1; static int File = 3; static void f(){ int Local = 0; }')
            report = predict([[p] for p in paths])
            self.assertEqual([c["symbol"] for c in report["collisions"]], ["cfg::Name"])

    def test_cross_group_patterns_against_linker(self):
        cases = [
            ("same_function", "int read(int x){return x;}", "int read(const int y){return y;}", True),
            ("c_linkage", 'namespace a { extern "C" int run(int){return 0;} }',
             'namespace b { extern "C" { int run(double){return 1;} } }', True),
            ("inherited_c_linkage", 'namespace a { extern "C" int run(int); int run(int){return 0;} }',
             'namespace b { extern "C" int run(int){return 1;} }', True),
            ("overload", "int run(int){return 0;}", "int run(double){return 1;}", False),
            ("separate_namespaces", "namespace a { int run(){return 0;} }",
             "namespace b { int run(){return 1;} }", False),
            ("internal_function", "static int f(); int f(){return 0;}", "int f(){return 1;}", False),
            ("inline_function", "inline int f(){return 1;}", "inline int f(){return 1;}", False),
            ("anonymous_function", "namespace { int f(){return 1;} }", "int f(){return 1;}", False),
            ("array", "int table[]={1,2};", "int table[2] = {3,4};", True),
            ("const_array", "const int table[]={1};", "const int table[]={2};", False),
            ("tls", "thread_local int id{1};", "thread_local int id{2};", True),
            ("static_tls", "static thread_local int id{1};", "static thread_local int id{2};", False),
            ("braced", "int count{1};", "int count{2};", True),
            ("extern_decl", "extern int count;", "int count{2};", False),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for label, left, right, duplicate in cases:
                with self.subTest(label=label):
                    sources = [root / "left.cpp", root / "right.cpp"]
                    for source, contents in zip(sources, (left, right)):
                        source.write_text(contents)
                    self.assertEqual(bool(predict([[p] for p in sources])["collisions"]), duplicate)
                    if sys.platform.startswith("linux") and shutil.which("clang++"):
                        objects = []
                        for source in sources:
                            obj = source.with_suffix(".o")
                            subprocess.run(["clang++", "-std=c++17", "-c", source, "-o", obj], check=True)
                            objects.append(obj)
                        link = subprocess.run(["clang++", "-r", *objects, "-o", root / "both.o"], capture_output=True)
                        self.assertEqual(link.returncode != 0, duplicate, link.stderr)

    def test_repair_exports_only_clean_candidate_and_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b, c = [root / name for name in ("a.cpp", "b.cpp", "c.cpp")]
            (root / "decl.h").write_text("extern const int Limit;")
            a.write_text('#include "decl.h"\n')
            b.write_text("const int Limit=1; int get(){return Limit;}")
            c.write_text("extern const int Limit=2;")
            paths = [[str(a), str(b)], [str(c)]]
            previous = root / "result.json"
            previous.write_text(json.dumps({"best_groups": paths, "standalone_sources": [str(c)]}))
            out = root / "fixed"
            output = io.StringIO()
            with patch.object(sys, "argv", ["check", str(previous), "--repair-dir", str(out)]), \
                 patch("subprocess.run", side_effect=AssertionError("compiler invoked")), redirect_stdout(output):
                self.assertEqual(main(), 0)
            report = json.loads(output.getvalue())
            self.assertEqual(report["repair"]["cuts"], [{"symbol": "Limit", "before_source": str(b)}])
            manifest = json.loads((out / "manifest.json").read_text())
            self.assertFalse(manifest["verified_at_search_time"])
            self.assertEqual(manifest["groups"], [[str(a)], [str(b)], [str(c)]])
            self.assertEqual(manifest["build_inputs"][-1], str(c))
            if sys.platform.startswith("linux") and shutil.which("clang++"):
                entry = root / "main.cpp"
                entry.write_text("extern const int Limit; int get(); int main(){return Limit+get()-3;}")
                subprocess.run(["clang++", "-nostdlib++", entry, *(out / p for p in manifest["build_inputs"]),
                                "-o", root / "app"], check=True)
                subprocess.run([root / "app"], check=True)
            c.write_text("int get(){return 0;}")
            unresolved = root / "unresolved"
            output = io.StringIO()
            with patch.object(sys, "argv", ["check", str(previous), "--repair-dir", str(unresolved)]), redirect_stdout(output):
                self.assertEqual(main(), 1)
            self.assertFalse(unresolved.exists())
            self.assertEqual(json.loads(output.getvalue())["collisions"][0]["review"],
                             "also_predicted_in_original_sources")
