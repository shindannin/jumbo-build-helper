from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch

from jumbo_helper.async_anneal import optimize_async
from jumbo_helper.compiler import Compilation
from jumbo_helper.config import CompilerOnlyChecker


class GreedyTests(unittest.TestCase):
    def test_parallel_first_fit_matches_serial_despite_completion_order(self):
        paths=[(Path('/tmp/greedy')/str(i)).resolve() for i in range(4)]
        outputs=[]
        for workers in [1,8]:
            active=peak=0;lock=threading.Lock()
            def compile_(group,*args):
                nonlocal active,peak
                with lock:
                    active+=1
                    if len(group)>1:peak=max(peak,active)
                try:
                    # Candidate for the first bin completes later than the second bin.
                    time.sleep(.02 if paths[0] in group else .002)
                    return Compilation('fail' if paths[0] in group and paths[1] in group else 'pass',0,'')
                finally:
                    with lock:active-=1
            with patch('jumbo_helper.verification.compile_group',side_effect=compile_),patch('jumbo_helper.async_anneal.neighbor') as neighbor:
                result=optimize_async(paths,CompilerOnlyChecker(),['compiler'],initializer='greedy',anneal=False,
                                      workers=workers,max_compiles=30)
            neighbor.assert_not_called()
            self.assertTrue(result['verified'])
            self.assertEqual(result['stats']['attempted'],0)
            self.assertEqual(result['stop_reason'],'annealing_disabled')
            self.assertEqual(result['greedy']['merged'],2)
            self.assertEqual(result['greedy']['compile_calls']+4,result['compile_calls'])
            outputs.append(result['best_groups'])
            if workers==8:self.assertGreater(peak,1)
        self.assertEqual(outputs[0],outputs[1])
        self.assertEqual(outputs[0],[[str(paths[i]) for i in [0,2,3]],[str(paths[1])]])

    def test_budget_preserves_verified_unprocessed_items(self):
        paths=[(Path('/tmp/greedy')/str(i)).resolve() for i in range(4)]
        with patch('jumbo_helper.verification.compile_group',return_value=Compilation('pass',0,'')):
            result=optimize_async(paths,CompilerOnlyChecker(),['compiler'],initializer='greedy',anneal=False,max_compiles=5)
        self.assertEqual(result['compile_calls'],5)
        self.assertEqual(result['best_group_count'],3)
        self.assertEqual(result['greedy']['stop_reason'],'compile_budget')
        self.assertEqual(sorted(p for g in result['best_groups'] for p in g),sorted(map(str,paths)))
        self.assertTrue(result['verified'])

    def test_greedy_resume_uses_groups_as_items_and_does_not_recompile_before_sa(self):
        paths=[(Path('/tmp/greedy')/str(i)).resolve() for i in range(4)]
        initial=(tuple(paths[:2]),tuple(paths[2:]))
        with patch('jumbo_helper.verification.compile_group',return_value=Compilation('pass',0,'')):
            result=optimize_async(paths,CompilerOnlyChecker(),['compiler'],initializer='greedy',initial_groups=initial,
                                  anneal=True,max_compiles=3)
        self.assertEqual(result['initial_group_count'],2)
        self.assertEqual(result['anneal_initial_group_count'],1)
        self.assertEqual(result['best_group_count'],1)
        self.assertEqual(result['compile_calls'],3)
        self.assertEqual(result['stop_reason'],'one_group')

    def test_indexed_rejection_is_auditable_without_compiling_that_candidate(self):
        class Reject:
            is_approximate=True
            def check_status(self,group):return 'fail'
        paths=[(Path('/tmp/greedy')/str(i)).resolve() for i in range(3)]
        rejected=[]
        with patch('jumbo_helper.verification.compile_group',return_value=Compilation('pass',0,'')):
            result=optimize_async(paths,Reject(),['compiler'],initializer='greedy',anneal=False,max_compiles=10,
                                  on_rejection=lambda g,status:rejected.append((g,status)))
        self.assertEqual(result['best_group_count'],3)
        self.assertEqual(result['compile_calls'],3)
        self.assertEqual(result['greedy']['fast_rejected'],3)
        self.assertEqual(len(rejected),3)

    def test_annealing_refines_greedy_result_without_new_baseline(self):
        a,b,c=[(Path('/tmp/greedy')/str(i)).resolve() for i in range(3)]
        def compile_(group,*args):
            return Compilation('fail' if group[0]==a and b in group else 'pass',0,'')
        with patch('jumbo_helper.verification.compile_group',side_effect=compile_) as compiler, patch(
                'jumbo_helper.async_anneal.neighbor',return_value=(((b,a,c),),'reorder')):
            result=optimize_async([a,b,c],CompilerOnlyChecker(),['compiler'],initializer='greedy',
                                  anneal=True,iterations=1,max_compiles=20)
        self.assertEqual(result['anneal_initial_group_count'],2)
        self.assertEqual(result['best_groups'],[[str(p) for p in [b,a,c]]])
        self.assertEqual(result['stats']['attempted'],1)
        calls=[tuple(call.args[0]) for call in compiler.call_args_list]
        self.assertEqual(len(calls),len(set(calls)))
