from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from jumbo_helper.checker import Checker
from jumbo_helper.fast import FastChecker
from jumbo_helper.link_risk import CandidateLinkScreen
from jumbo_helper.macro_redefinition import macro_errors_enabled


class MacroRedefinitionTests(unittest.TestCase):
    def test_warning_options(self):
        for flags in (['/we4005'], ['/WX'], ['-Werror'], ['-Werror=macro-redefined']):
            self.assertTrue(macro_errors_enabled(flags))
        for flags in ([], ['/WX', '/WX-'], ['/we4005', '/wd4005'],
                      ['-Werror', '-Wno-error=macro-redefined'], ['-w', '-Werror']):
            self.assertFalse(macro_errors_enabled(flags))

    def test_source_only_cases(self):
        cases = [
            ('#define N 1', '#define N 2', True),
            ('#define N 1', '#define N /*comment*/ 1', False),
            ('#define F(x) (x+1)', '#define F(x) (x+2)', True),
            ('#define F(x) (x+1)', '#define F(x)  (x+1)', False),
            ('#define N 1', '#undef N\n#define N 2', False),
            ('#define N 1\n#undef N', '#define N 2', False),
            ('#define N 1', '#if 0\n#define N 2\n#endif', False),
            ('/*\n#define N 1\n*/', '#define N 2', False),
            ('#define N "http://a"', '#define N "http://b"', True),
            ('#define N 1', '#define N \\\n  1', False),
            ('#define N 1', '#include "uninspected.h"\n#define N 2', False),
            ('#define N 1', '#pragma warning(disable:4005)\n#define N 2', False),
        ]
        with tempfile.TemporaryDirectory() as tmp, patch('subprocess.run', side_effect=AssertionError):
            a, b = [Path(tmp)/name for name in ('a.cpp','b.cpp')]
            for left, right, rejected in cases:
                with self.subTest(left=left,right=right):
                    a.write_text(left); b.write_text(right)
                    screen = CandidateLinkScreen([], macro_errors=True)
                    self.assertEqual(screen.allows(((a,b),)), not rejected)
                    self.assertTrue(screen.allows(((a,), (b,))))
                    self.assertTrue(CandidateLinkScreen([]).allows(((a,b),)))

    def test_indexed_prediction_without_compiling_the_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            a,b = [Path(tmp)/name for name in ('a.cpp','b.cpp')]
            a.write_text('#define SIZE 8\n')
            b.write_text('#define SIZE 16\n')
            checker = Checker()
            checker.prepare([a,b])
            with patch('subprocess.run', side_effect=AssertionError):
                strict = FastChecker(checker, macro_errors=True)
                self.assertEqual(strict.check_status([a,b]), 'fail')
                self.assertTrue(any('JBH-C101: SIZE' in r for r in strict.check([a,b]).reasons))
                self.assertEqual(FastChecker(checker).check_status([a,b]), 'pass')
