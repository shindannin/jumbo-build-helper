from collections import Counter
import json
import tempfile
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

from jumbo_helper.checker import Checker
from jumbo_helper.context_index import ContextIndex
from jumbo_helper.fast import FastChecker
from tests.build_diagnostic_examples import CASES
from tests.cases import CASES as ORIGINAL_CASES


class ContextTests(unittest.TestCase):
    def prepare(self, root, texts):
        paths = [root / f's{i}.cpp' for i in range(len(texts))]
        for path, text in zip(paths, texts):
            path.write_text(text + '\n')
        checker = Checker(['clang++', '-std=c++17'])
        checker.prepare(paths)
        contexts = ContextIndex(checker, workers=2)
        return paths, contexts, FastChecker(checker, macro_errors=True, contexts=contexts)

    def test_catalog_without_per_candidate_process_or_source_reads(self):
        reverse_fails = {'C101','C102','C104','C105','C106','C107','C108','C109'}
        for code, _, a, b, _ in CASES:
            if code.startswith('L') or code == 'C000':
                continue
            with self.subTest(code=code), tempfile.TemporaryDirectory() as tmp:
                paths, _, fast = self.prepare(Path(tmp), [a,b])
                with patch('subprocess.run', side_effect=AssertionError), patch.object(Path, 'read_text', side_effect=AssertionError):
                    self.assertEqual(fast.check_status(paths), 'fail')
                    self.assertEqual(fast.check_status(paths[::-1]), 'fail' if code in reverse_fails else 'pass')

    def test_two_macros_and_rescuing_declaration(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths, ctx, fast = self.prepare(Path(tmp), [
                '#define ENABLE\nint supplied;',
                '#define OTHER',
                '#ifdef ENABLE\nint x = supplied;\n#endif\n#ifdef OTHER\nint y;\n#endif',
            ])
            for variant in ([paths[0], paths[2]], paths):
                reason, uncertainty = ctx.evaluate(tuple(map(str,variant)))
                self.assertIsNone(reason)
                self.assertTrue(uncertainty)
                self.assertEqual(fast.check_status(variant), 'pass')
                self.assertEqual(fast.check(variant).status, 'unknown')

    def test_undef_removes_prior_condition(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths, _, fast = self.prepare(Path(tmp), ['#define FLAG', '#undef FLAG',
                                                       '#ifdef FLAG\n#error bad\n#endif'])
            self.assertEqual(fast.check_status([paths[0],paths[2]]), 'fail')
            self.assertEqual(fast.check_status(paths), 'pass')

    @unittest.skipUnless(shutil.which('clang++-18'), 'baseline requires Clang 18')
    def test_original_corpus_against_recorded_clang_results(self):
        report = Path(__file__).resolve().parents[1] / 'reports' / 'synthetic-improved-results.json'
        rows = json.loads(report.read_text(encoding='utf-8'))['cases']
        expected = {(r['name'], r['direction']): r['compiler']['status'] for r in rows}
        counts = Counter()
        for case in ORIGINAL_CASES:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                files = {'a.cpp': case.a, 'b.cpp': case.b}
                if case.c is not None:
                    files['c.cpp'] = case.c
                for name, content in {**files, **case.headers}.items():
                    (root/name).write_text(content + '\n')
                paths = [root / name for name in files]
                checker = Checker(['clang++-18', '-std=c++17'])
                checker.prepare(paths)
                fast = FastChecker(checker, contexts=ContextIndex(checker))
                with patch('subprocess.run', side_effect=AssertionError):
                    for direction, group in [('forward', paths), ('reverse', paths[::-1])]:
                        status = fast.check(group).status
                        actual = expected[case.name, direction]
                        self.assertIn(status, (actual, 'unknown'), (case.name, direction, actual, status))
                        counts[status] += 1
        self.assertEqual(sum(counts.values()), len(expected))
        self.assertLessEqual(counts['unknown'], 9)
