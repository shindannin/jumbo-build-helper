import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from jumbo_helper.anneal import VerificationError
from jumbo_helper.async_anneal import optimize_async
from jumbo_helper.compiler import Compilation
from jumbo_helper.config import CompilerOnlyChecker
from jumbo_helper.resume import load_best, validate_partition


class ResumeTests(unittest.TestCase):
    def test_saved_partition_preserves_order_and_rejects_bad_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            a,b,c=[Path(directory)/n for n in ['a.cpp','b.cpp','c.cpp']]
            saved=Path(directory)/'result.json'
            saved.write_text(json.dumps({'verified':True,'best_groups':[[str(b),str(a)],[str(c)]]}))
            self.assertEqual(load_best(saved,[a,b,c]),((b,a),(c,)))
            for groups in [[[a],[a,b,c]],[[a,b]],[[a,b,c,Path(directory)/'extra.cpp']],[[a,b,c],[]]]:
                with self.assertRaises(ValueError):validate_partition(groups,[a,b,c])
            saved.write_text(json.dumps({'verified':False,'best_groups':[[str(a)]]}))
            with self.assertRaises(ValueError):load_best(saved,[a])

    def test_resume_reverifies_groups_not_every_source(self):
        paths=[(Path('/tmp/resume')/str(i)).resolve() for i in range(4)]
        initial=(tuple(paths[:2]),tuple(paths[2:]))
        with patch('jumbo_helper.verification.compile_group',return_value=Compilation('pass',0,'')) as compile_:
            result=optimize_async(paths,CompilerOnlyChecker(),['compiler'],initial_groups=initial,max_compiles=2)
        self.assertEqual(compile_.call_count,2)
        self.assertEqual({tuple(c.args[0]) for c in compile_.call_args_list},set(initial))
        self.assertEqual(result['initial_group_count'],2)
        self.assertEqual(result['best_group_count'],2)
        self.assertEqual(result['stats']['attempted'],0)
        self.assertEqual(result['stop_reason'],'compile_budget')

    def test_changed_inputs_abort_before_search(self):
        paths=[Path('/tmp/resume')/str(i) for i in range(2)]
        with patch('jumbo_helper.verification.compile_group',return_value=Compilation('fail',0,'error: changed header')), patch('jumbo_helper.async_anneal.neighbor') as neighbor:
            with self.assertRaisesRegex(VerificationError,'changed header'):
                optimize_async(paths,CompilerOnlyChecker(),['compiler'],initial_groups=[paths])
        neighbor.assert_not_called()

    def test_resumed_best_can_improve(self):
        paths=[(Path('/tmp/resume')/str(i)).resolve() for i in range(4)]
        initial=(tuple(paths[:2]),tuple(paths[2:]))
        with patch('jumbo_helper.verification.compile_group',return_value=Compilation('pass',0,'')), patch(
                'jumbo_helper.async_anneal.neighbor',return_value=((tuple(paths),),'merge')):
            result=optimize_async(paths,CompilerOnlyChecker(),['compiler'],initial_groups=initial,
                                  iterations=1,max_compiles=3)
        self.assertEqual(result['initial_group_count'],2)
        self.assertEqual(result['best_group_count'],1)
        self.assertEqual(result['compile_calls'],3)

    def test_failed_candidate_does_not_promote_unverified_singletons(self):
        paths=[(Path('/tmp/resume')/str(i)).resolve() for i in range(7)]
        a,b,c,d,e,f,g=paths
        initial=((a,b),(c,d),(e,),(f,),(g,))
        candidate=((a,c),(b,d),(e,f,g))
        def compile_(group,*args):
            return Compilation('fail' if tuple(group) in [(b,d),(b,),(d,)] else 'pass',0,'test diagnostic')
        with patch('jumbo_helper.verification.compile_group',side_effect=compile_), patch('jumbo_helper.async_anneal.neighbor',return_value=(candidate,'merge')):
            result=optimize_async(paths,CompilerOnlyChecker(),['compiler'],initial_groups=initial,
                                  iterations=1,workers=3,max_compiles=8)
        self.assertTrue(result['verified'])
        self.assertEqual(result['best_group_count'],5)
        self.assertEqual(result['best_groups'],[[str(p) for p in group] for group in initial])
