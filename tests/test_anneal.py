from pathlib import Path
from types import SimpleNamespace
import random
import unittest
from unittest.mock import patch
from jumbo_helper.anneal import neighbor,optimize,VerificationError
from jumbo_helper.compiler import Compilation


class AnnealTests(unittest.TestCase):
    def test_neighbors_preserve_each_source_once(self):
        rng=random.Random(5)
        state=tuple((Path(str(i)),) for i in range(8))
        for _ in range(3000):
            candidate,_=neighbor(state,rng)
            if candidate is not None:
                self.assertTrue(all(candidate))
                self.assertEqual(sorted(x for g in candidate for x in g),[Path(str(i)) for i in range(8)])
                state=candidate

    def test_verified_best_rejects_compiler_failure_and_objective_is_only_count(self):
        paths=[Path('/tmp/anneal-test')/str(i) for i in range(4)]
        # Heuristic deliberately misses every conflict and supplies no risk score.
        fast=SimpleNamespace(check=lambda group:SimpleNamespace(status='pass'))
        def compile_(group,*args):
            status='fail' if paths[0] in group and paths[1] in group else 'pass'
            return Compilation(status,0,'actual collision' if status=='fail' else '')
        with patch('jumbo_helper.anneal.compile_group',side_effect=compile_):
            result=optimize(paths,fast,['compiler'],seed=3,iterations=2000,seconds=30,max_compiles=100)
        self.assertEqual(result['best_group_count'],2)
        self.assertGreater(result['stats']['compiler_rejected'],0)
        self.assertGreater(result['stats']['accepted_worse'],0)
        self.assertTrue(all(not(str(paths[0]) in g and str(paths[1]) in g) for g in result['best_groups']))
        self.assertEqual(len(result['checks']),len({tuple(r['sources']) for r in result['checks']}))
        self.assertTrue(all(b['groups']<a['groups'] for a,b in zip(result['trajectory'],result['trajectory'][1:])))

    def test_budget_returns_valid_singletons(self):
        paths=[Path('/tmp/anneal-test')/str(i) for i in range(3)]
        fast=SimpleNamespace(check=lambda group:SimpleNamespace(status='pass'))
        with patch('jumbo_helper.anneal.compile_group',return_value=Compilation('pass',0,'')):
            result=optimize(paths,fast,['compiler'],iterations=100,max_compiles=3)
        self.assertEqual(result['best_group_count'],3)
        self.assertEqual(result['stop_reason'],'compile_budget')
        self.assertTrue(result['verified'])

    def test_infrastructure_failure_is_not_invalid_partition(self):
        fast=SimpleNamespace(check=lambda group:SimpleNamespace(status='pass'))
        with patch('jumbo_helper.anneal.compile_group',return_value=Compilation('timeout',0,'')):
            with self.assertRaises(VerificationError):optimize([Path('/tmp/a')],fast,['compiler'])
