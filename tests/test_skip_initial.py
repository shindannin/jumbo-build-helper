import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from jumbo_helper.__main__ import main
from jumbo_helper.async_anneal import optimize_async
from jumbo_helper.compiler import Compilation
from jumbo_helper.config import CompilerOnlyChecker
from jumbo_helper.initial_checks import use_initial_checks


class SkipInitialTests(unittest.TestCase):
    def paths(self,n):return [(Path('/tmp/skip-initial')/str(i)).resolve() for i in range(n)]

    def run_split(self,paths,predicate,**kwargs):
        def compile_(group,*args):return Compilation('pass' if predicate(tuple(group)) else 'fail',0,'test diagnostic')
        with patch('jumbo_helper.verification.compile_group',side_effect=compile_):
            return optimize_async(paths,CompilerOnlyChecker(),['compiler'],initializer='split',**kwargs)

    def test_compatible_project_merges_parallel_ranges(self):
        paths=self.paths(100)
        result=self.run_split(paths,lambda g:True)
        self.assertTrue(result['verified'])
        self.assertEqual(result['compile_calls'],15)
        self.assertEqual(result['initialization']['starting_groups'],8)
        self.assertEqual(sorted(len(c['sources']) for c in result['checks'][:8]), [12]*4+[13]*4)
        self.assertEqual(result['initial_compile_calls'],0)
        self.assertEqual(result['best_groups'],[list(map(str,paths))])
        self.assertFalse(result['initial_check_performed'])

    def test_all_failed_ranges_are_processed_without_a_compile_cap(self):
        paths=self.paths(16)
        result=self.run_split(paths,lambda g:len(g)==1,anneal=False)
        self.assertTrue(result['verified'])
        self.assertEqual(result['best_group_count'],16)
        self.assertGreater(result['compile_calls'],16)
        self.assertEqual(result['unverified_groups'],[])

    def test_single_source_failure_retains_other_successes(self):
        paths=self.paths(4)
        result=self.run_split(paths,lambda g:paths[1] not in g)
        self.assertFalse(result['verified'])
        self.assertEqual(result['failed_groups'],[[str(paths[1])]])
        self.assertEqual(result['unverified_groups'],[])
        self.assertEqual(result['stop_reason'],'initialization_source_failed')
        self.assertEqual(sorted(p for g in result['partial_groups'] for p in g),sorted(str(p) for p in paths if p!=paths[1]))

    def test_recursive_split_can_complete_and_seed_annealing(self):
        paths=self.paths(8)
        result=self.run_split(paths,lambda g:len(g)<=2,iterations=20)
        self.assertTrue(result['verified'])
        self.assertTrue(result['annealing_executed'])
        self.assertEqual([p for g in result['best_groups'] for p in g],list(map(str,paths)))
        self.assertTrue(all(len(g)<=2 for g in result['best_groups']))

    def test_policy_preserves_other_modes_and_resume(self):
        self.assertFalse(use_initial_checks('auto','split',True,False))
        for mode in ['single','greedy','bisect']:
            self.assertTrue(use_initial_checks('auto',mode,True,False))
            with self.assertRaises(ValueError):use_initial_checks('off',mode,True,False)
        self.assertTrue(use_initial_checks('auto','split',True,True))
        self.assertTrue(use_initial_checks('auto','split',False,False))
        result=self.run_split(self.paths(2),lambda g:True,initial_check='on')
        self.assertEqual(result['initial_compile_calls'],2)

    def test_cli_writes_incomplete_json_skips_export_and_returns_error(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(io.StringIO()) as stderr:
            root=Path(directory)
            for name in ['a.cpp','b.cpp']:(root/name).write_text('int value;')
            config=root/'config.json';config.write_text(json.dumps({'sources':['a.cpp','b.cpp']}))
            output=root/'result.json';export=root/'jumbo'
            argv=['helper','--config',str(config),'--checker','compiler','--optimize','--compile-only','--initializer','split',
                  '--result-file',str(output),'--output-dir',str(export),'--log-file',str(root/'run.log')]
            with patch.object(sys,'argv',argv),patch('jumbo_helper.verification.compile_group',return_value=Compilation('fail',0,'collision')):
                self.assertEqual(main(),2)
            result=json.loads(output.read_text(encoding='utf-8'))
            self.assertFalse(result['verified'])
            self.assertEqual(len(result['failed_groups']),2)
            self.assertFalse(export.exists())
            self.assertIn('INCOMPLETE',stderr.getvalue())
            self.assertIn('initial=0, candidates=2',stderr.getvalue())
