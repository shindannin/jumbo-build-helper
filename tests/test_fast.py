from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from jumbo_helper import Checker
from jumbo_helper.fast import FastChecker


class FastTests(unittest.TestCase):
    def prepare(self, codes):
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup)
        paths=[]
        for i,code in enumerate(codes):
            path=Path(directory.name)/f'{i}.cpp';path.write_text(code);paths.append(path)
        checker=Checker();checker.prepare(paths)
        return FastChecker(checker),paths

    def test_collision_overload_and_no_process_or_file_reads(self):
        fast,p=self.prepare(['static int x;', 'static int x;', 'void f(int){}','void f(double){}'])
        with patch('subprocess.run',side_effect=AssertionError('process')), patch('pathlib.Path.read_text',side_effect=AssertionError('read')), patch('pathlib.Path.resolve',side_effect=AssertionError('resolve')):
            self.assertEqual(fast.check(p[:2]).status,'fail')
            self.assertEqual(fast.check(p[2:]).status,'pass')
            count=fast.pair_evaluations;fast.check(p[:2]);self.assertEqual(fast.pair_evaluations,count)

    def test_anonymous_lookup_requires_unqualified_reference(self):
        fast,p=self.prepare(['namespace {int value;}','int value; int f(){return value;}','int value; int f(){return ::value;}'])
        self.assertEqual(fast.check(p[:2]).status,'fail')
        self.assertEqual(fast.check([p[0],p[2]]).status,'pass')

    def test_risk_does_not_mean_unknown(self):
        fast,p=self.prepare(['#define VALUE void\nint apple;', 'int VALUE;'])
        result=fast.check(p)
        self.assertEqual(result.status,'pass') # intentionally approximate; actual compile fails
        self.assertGreater(result.risks,0)
        fast.record_failure(p,'actual compiler rejected group')
        self.assertEqual(fast.check(p).status,'fail')
        self.assertEqual(fast.check(list(reversed(p))).status,'pass')

    def test_delta_matches_recompute_including_order(self):
        fast,p=self.prepare(['extern int x;','static int x;','int y;','#define x renamed\nint z;'])
        left=fast.group_score(p[:2]);right=fast.group_score(p[2:])
        for item in p[:2]:
            for pos in range(3):
                a,b=fast.move(left,right,item,pos)
                self.assertEqual(a,fast.group_score([Path(x) for x in a.paths]))
                self.assertEqual(b,fast.group_score([Path(x) for x in b.paths]))

    def test_distinct_and_prepared_sources_required(self):
        fast,p=self.prepare(['int x;'])
        with self.assertRaises(ValueError):fast.check([p[0],p[0]])
        with self.assertRaises(ValueError):fast.check([Path('missing.cpp')])
