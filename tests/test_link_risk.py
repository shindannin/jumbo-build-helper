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

    def test_additional_variable_patterns(self):
        cases = [
            ('namespace a { extern "C" { int token = 1; } }',
             'namespace b { extern "C" int token = 2; }', True),
            ('extern "C" int token;', 'extern "C" int token = 2;', False),
            ('namespace a { extern "C" int token = 1; }',
             'namespace b { extern "C" void token() {} }', True),
            ('namespace t { struct X {}; } t::X obj{};',
             'namespace t { struct X {}; } t::X obj{};', True),
            ('struct X {}; const struct X obj{};', 'struct X {}; const struct X obj{};', False),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for left, right, collision in cases:
                paths = [root / n for n in ("a.cpp", "b.cpp")]
                for path, code in zip(paths, (left, right)):
                    path.write_text(code)
                with self.subTest(left=left):
                    self.assertEqual(bool(predict([[p] for p in paths])["collisions"]), collision)
                    if sys.platform.startswith("linux") and shutil.which("clang++"):
                        for p in paths:
                            subprocess.run(["clang++", "-c", p, "-o", p.with_suffix(".o")], check=True)
                        link = subprocess.run(["clang++", "-r", *(p.with_suffix(".o") for p in paths),
                                               "-o", root / "both.o"], capture_output=True)
                        self.assertEqual(link.returncode != 0, collision, link.stderr)

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("clang++"), "Linux Clang link test")
    def test_split_to_export_with_c_variable_linkage_repair(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inc = root / "include"
            inc.mkdir()
            (inc / "api.h").write_text('namespace a { extern "C" int token; }')
            texts = ['#include <api.h>\nstatic int barrier=1;', 'namespace a { int token=1; }',
                     'static int barrier=2;', 'namespace b { extern "C" { int token=2; } }']
            names = []
            for i, text in enumerate(texts):
                name = f"{i}.cpp"
                (root / name).write_text(text)
                names.append(name)
            (root / "config.json").write_text(json.dumps({"sources": names, "working_directory": ".",
                "compiler": {"kind": "clang", "flags": ["-I", "include"]}}))
            cmd = [sys.executable, "-m", "jumbo_helper", "--config", str(root / "config.json"),
                   "--checker", "compiler", "--optimize", "--compile-only", "--initializer", "split", "--anneal", "off",
                   "--jobs", "1", "--repair-link-risk", "--result-file", str(root / "result.json"),
                   "--output-dir", str(root / "export"), "--log-file", str(root / "log")]
            proc = subprocess.run(cmd, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            result = json.loads((root / "result.json").read_text())
            self.assertTrue(result["verified"])
            self.assertEqual(len(result["search_best_groups"]), 2)
            self.assertEqual(result["best_group_count"], 3)
            self.assertEqual(result["link_risk"]["repair"]["cuts"][0]["before_source"], str(root / names[1]))
            manifest = json.loads((root / "export/manifest.json").read_text())
            entry = root / "main.cpp"
            entry.write_text('namespace a { extern int token; } extern "C" int token; int main(){return a::token+token-3;}')
            subprocess.run(["clang++", "-nostdlib++", "-I", inc, entry,
                            *(root / "export" / p for p in manifest["build_inputs"]), "-o", root / "app"], check=True)
            subprocess.run([root / "app"], check=True)

    def test_unresolved_risk_does_not_export(self):
        from jumbo_helper.post_repair import repair_search_result
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / n for n in ("a.cpp", "b.cpp")]
            for path in paths:
                path.write_text('extern "C" int state = 0;')
            original = [[str(p)] for p in paths]
            result = {"best_groups": original, "verified": True}
            with patch("subprocess.run", side_effect=AssertionError("unexpected compilation")):
                repair_search_result(result, ["compiler"], 8, 60, Mock())
            self.assertFalse(result["verified"])
            self.assertEqual(result["best_groups"], [])
            self.assertEqual(result["search_best_groups"], original)
            self.assertEqual(result["stop_reason"], "link_risk_unresolved")

    def test_repair_skips_unchanged_group_scans(self):
        from jumbo_helper.link_risk import repair_partition
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            groups = []
            for i in range(3):
                a, b, c = [root / f"{s}{i}.cpp" for s in "abc"]
                a.write_text(f"extern const int value{i};")
                b.write_text(f"const int value{i} = 1;")
                c.write_text(f"extern const int value{i} = 2;")
                groups.extend([[a, b], [c]])
            updates = []
            repaired, report = repair_partition(groups, (), updates.append)
            self.assertEqual(len(report["repair"]["cuts"]), 3)
            self.assertEqual(report["collisions"], predict(repaired)["collisions"])
            # Source-level notifications are emitted only on traversal. A
            # singleton unaffected by any of the three trials is visited once.
            self.assertEqual(sum(s.endswith(" c0.cpp") for s in updates), 1)

    def test_independent_scans_overlap_and_keep_serial_result_order(self):
        from threading import Barrier
        from jumbo_helper.link_risk import file_events, repair_partition
        with tempfile.TemporaryDirectory() as tmp:
            groups = []
            for number in range(8):
                source = Path(tmp) / f"{number}.cpp"
                source.write_text("int common = 1;")
                groups.append([source])
            serial = repair_partition(groups, ())
            barrier = Barrier(8)
            def synchronized_events(path):
                barrier.wait(timeout=5)
                return file_events(path)
            with patch("jumbo_helper.link_risk.file_events", synchronized_events):
                self.assertEqual(repair_partition(groups, (), workers=8), serial)


class SearchLinkScreenTests(unittest.TestCase):
    def test_order_changes_update_only_changed_groups(self):
        from jumbo_helper.link_risk import CandidateLinkScreen
        with tempfile.TemporaryDirectory() as tmp:
            a, b, c = [Path(tmp) / name for name in ('a.cpp', 'b.cpp', 'c.cpp')]
            a.write_text('extern const int Limit;')
            b.write_text('const int Limit=1;')
            c.write_text('extern const int Limit=2;')
            screen = CandidateLinkScreen([])
            for groups, expected, scans in [
                (((a, b), (c,)), False, 2),
                (((b, a), (c,)), True, 3),
                (((c,), (a, b)), False, 3),
            ]:
                self.assertEqual(screen.allows(groups), expected)
                self.assertEqual(screen.symbols.cache_info().misses, scans)
                self.assertEqual(bool(predict(groups)['collisions']), not expected)

    def test_rejected_and_failed_candidates_do_not_lower_best_bound(self):
        from jumbo_helper.async_anneal import optimize_async
        from jumbo_helper.config import CompilerOnlyChecker
        from jumbo_helper.compiler import Compilation
        from jumbo_helper.link_risk import CandidateLinkScreen
        with tempfile.TemporaryDirectory() as tmp:
            a, b, c = [Path(tmp) / name for name in ('a.cpp', 'b.cpp', 'c.cpp')]
            a.write_text('extern const int Limit;')
            b.write_text('const int Limit=1;')
            c.write_text('extern const int Limit=2;')
            initial = ((a, b), (c,))
            miss = ((b, a), (c,))
            winner = ((a, c), (b,))
            links = []
            def verify(groups):
                links.append(groups)
                return groups == winner
            def propose(*args):
                return (winner if links else miss), 'swap'
            with patch('jumbo_helper.verification.compile_group', return_value=Compilation('pass', 0, '')), \
                 patch('jumbo_helper.async_anneal.neighbor', side_effect=propose):
                result = optimize_async([a, b, c], CompilerOnlyChecker(), ['compiler'], workers=1,
                                        initial_groups=initial, link_screen=CandidateLinkScreen([]),
                                        verify_link=verify, iterations=20000, seconds=1)
            self.assertEqual(links, [miss, winner])
            self.assertEqual(result['best_groups'], [list(map(str, g)) for g in winner])
            self.assertGreater(result['stats']['link_screen']['rejected'], 0)

    def test_same_group_build_screen_against_compiler(self):
        from jumbo_helper.link_risk import CandidateLinkScreen
        cases = [
            ('static int count;', 'static int count;', False),
            ('namespace { int f(int x){return x;} }', 'namespace { int f(int y){return y;} }', False),
            ('const int n=1;', 'const int n=2;', False),
            ('int f(int x){return x;}', 'int f(double x){return 1;}', True),
            ('static int f(int);', 'static int f(int x){return x;}', True),
            ('#if 0\nstatic int n;\n#endif', 'static int n;', True),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            a,b,jumbo = [Path(tmp)/f for f in ('a.cpp','b.cpp','jumbo.cpp')]
            jumbo.write_text('#include "a.cpp"\n#include "b.cpp"\n')
            for left,right,expected in cases:
                with self.subTest(left=left):
                    a.write_text(left); b.write_text(right)
                    screen = CandidateLinkScreen([])
                    self.assertEqual(screen.allows(((a,b),)), expected)
                    self.assertTrue(screen.allows(((a,b),), {(a,b):'pass'}))
                    if shutil.which('clang++'):
                        run = subprocess.run(['clang++','-fsyntax-only',jumbo], capture_output=True)
                        self.assertEqual(run.returncode == 0, expected, run.stderr)

    def test_equal_score_link_collision_never_becomes_current(self):
        from jumbo_helper.async_anneal import optimize_async
        from jumbo_helper.config import CompilerOnlyChecker
        from jumbo_helper.compiler import Compilation
        from jumbo_helper.link_risk import CandidateLinkScreen
        with tempfile.TemporaryDirectory() as tmp:
            a,b,c = [Path(tmp)/f for f in ('a.cpp','b.cpp','c.cpp')]
            a.write_text('extern const int n;')
            b.write_text('const int n=1;')
            c.write_text('extern const int n=2;')
            original = ((b,a),(c,))
            def propose(state, rng):
                self.assertEqual(state, original)
                return ((a,b),(c,)), 'reorder'
            with patch('jumbo_helper.verification.compile_group',return_value=Compilation('pass',0,'')) as compile_, \
                 patch('jumbo_helper.async_anneal.neighbor',side_effect=propose):
                result=optimize_async([a,b,c],CompilerOnlyChecker(),['compiler'],initial_groups=original,
                                      iterations=25,seconds=10,link_screen=CandidateLinkScreen([]))
            self.assertEqual(compile_.call_count,2)
            self.assertEqual(result['stats']['accepted'],0)
            self.assertEqual(result['stats']['link_screen']['rejected'],25)
