from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from jumbo_helper import Checker
from jumbo_helper.hybrid import HybridChecker
from jumbo_helper.compiler import Compilation, compile_group


class HybridTests(unittest.TestCase):
    def test_real_macro_failure_order_and_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            a, b = Path(directory)/'a.cpp', Path(directory)/'b.cpp'
            a.write_text('#define VALUE void\nint apple;')
            b.write_text('int VALUE;')
            checker = Checker()
            checker.prepare([a,b])
            hybrid = HybridChecker(checker)
            self.assertEqual(checker.check([a,b]).status, 'unknown')
            self.assertEqual(hybrid.check([a,b]).status, 'fail')
            with patch('subprocess.run', side_effect=AssertionError('cached query started compiler')):
                self.assertTrue(hybrid.check([a,b]).cache_hit)
                self.assertEqual(hybrid.check([b,a]).status, 'pass')
            self.assertEqual(hybrid.calls, 1)

    def test_template_success_and_failure_match_real_codegen(self):
        with tempfile.TemporaryDirectory() as directory:
            a,b,c = [Path(directory)/name for name in ['a.cpp','b.cpp','c.cpp']]
            a.write_text('template<class T> struct Apple {};')
            b.write_text('template<class T> struct Orange {};')
            c.write_text('template<class T> struct Apple {};')
            checker=Checker();checker.prepare([a,b,c]);hybrid=HybridChecker(checker)
            for paths in [[a,b],[a,c]]:
                predicted=hybrid.check(paths)
                actual=compile_group(paths,['clang++','-std=c++17','-c','{source}','-o','{object}'])
                self.assertEqual(predicted.status,actual.status)
                self.assertEqual(predicted.method,'frontend')

    def test_transient_failure_remains_unknown_and_is_not_cached(self):
        with tempfile.TemporaryDirectory() as directory:
            a=Path(directory)/'a.cpp';a.write_text('template<class T> struct Apple {};')
            checker=Checker();checker.prepare([a]);hybrid=HybridChecker(checker)
            with patch('jumbo_helper.hybrid.compile_group',return_value=Compilation('timeout',0,'timeout')):
                self.assertEqual(hybrid.check([a]).status,'unknown')
                self.assertEqual(hybrid.check([a]).status,'unknown')
            self.assertEqual(hybrid.calls,2)
