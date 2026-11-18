from pathlib import Path
import threading
import unittest
from unittest.mock import patch

from jumbo_helper.async_anneal import optimize_async
from jumbo_helper.compiler import Compilation
from jumbo_helper.config import CompilerOnlyChecker
from jumbo_helper.range_initializers import RangeChecks
from jumbo_helper.verification import AsyncVerifier


class RangeInitializerTests(unittest.TestCase):
    def paths(self,n):return [(Path('/tmp/range-test')/str(i)).resolve() for i in range(n)]

    def run_mode(self,mode,paths,predicate,**kwargs):
        def compile_(group,*args):return Compilation('pass' if predicate(tuple(group)) else 'fail',0,'test')
        with patch('jumbo_helper.verification.compile_group',side_effect=compile_):
            return optimize_async(paths,CompilerOnlyChecker(),['compiler'],initializer=mode,anneal=False,
                                  initial_check='on',**kwargs)

    def test_all_compatible_reduces_compiles(self):
        paths=self.paths(64)
        counts={}
        for mode in ['greedy','bisect','split']:
            result=self.run_mode(mode,paths,lambda g:True,workers=8)
            self.assertEqual(result['best_group_count'],1)
            counts[mode]=result['compile_calls']-len(paths)
        self.assertEqual(counts,{'greedy':63,'bisect':6,'split':15})

    def test_monotone_bounds_preserve_coverage_and_order(self):
        paths=self.paths(17)
        for mode in ['bisect','split']:
            for workers in [1,8]:
                result=self.run_mode(mode,paths,lambda g:len(g)<=4,workers=workers)
                self.assertTrue(result['verified'])
                self.assertEqual([p for g in result['best_groups'] for p in g],list(map(str,paths)))
                self.assertTrue(all(len(g)<=4 for g in result['best_groups']))
                if mode=='bisect':self.assertEqual(list(map(len,result['best_groups'])),[4,4,4,4,1])

    def test_nonmonotone_success_is_only_adopted_if_actually_verified(self):
        paths=self.paths(8)
        for mode in ['bisect','split']:
            result=self.run_mode(mode,paths,lambda g:len(g) in {1,3,8},workers=8)
            self.assertTrue(result['verified'])
            actual={tuple(c['sources']):c['status'] for c in result['checks']}
            self.assertTrue(all(actual[tuple(g)]=='pass' for g in result['best_groups']))

    def test_all_ranges_complete_without_a_compile_cap(self):
        paths=self.paths(11)
        for mode in ['bisect','split']:
            result=self.run_mode(mode,paths,lambda g:len(g)<=3)
            self.assertGreater(result['compile_calls'],len(paths))
            self.assertTrue(result['verified'])
            self.assertEqual([p for g in result['best_groups'] for p in g],list(map(str,paths)))
            actual={tuple(c['sources']):c['status'] for c in result['checks']}
            self.assertTrue(all(actual[tuple(g)]=='pass' for g in result['best_groups']))

    def test_split_cleanup_tests_odd_boundaries(self):
        a,b,c,d=self.paths(4)
        result=self.run_mode('split',[a,b,c,d],lambda g:len(g)==1 or g==(b,c))
        self.assertEqual(result['best_groups'],[[str(a)],[str(b),str(c)],[str(d)]])
        self.assertEqual(result['initialization']['cleanup_merges'],1)

    def test_parallel_probes_and_split_ranges_use_eight_workers(self):
        paths=self.paths(256)
        for mode in ['bisect','split']:
            barrier=threading.Barrier(8)
            def compile_(group,*args):
                # Exponential probes have 8 lengths; subdivision reaches 8 ranges of 32.
                if (mode=='bisect' and len(group)>1) or (mode=='split' and len(group)==32):
                    barrier.wait(timeout=5)
                return Compilation('pass' if mode=='bisect' or len(group)<=32 else 'fail',0,'')
            with patch('jumbo_helper.verification.compile_group',side_effect=compile_):
                result=optimize_async(paths,CompilerOnlyChecker(),['compiler'],initializer=mode,anneal=False,)
            self.assertEqual(result['initialization']['peak_active_compiles'],8)

    def test_resume_then_annealing_reuses_initial_checks(self):
        paths=self.paths(6);initial=(tuple(paths[:3]),tuple(paths[3:]))
        for mode in ['bisect','split']:
            with patch('jumbo_helper.verification.compile_group',return_value=Compilation('pass',0,'')):
                result=optimize_async(paths,CompilerOnlyChecker(),['compiler'],initializer=mode,
                                      initial_groups=initial,anneal=True)
            self.assertEqual(result['best_group_count'],1)
            self.assertEqual(result['compile_calls'],3)
            self.assertEqual(result['initialization']['processed_sources'],6)

    def test_heuristic_rejections_can_be_audited(self):
        class Reject:
            def check_status(self,group):return 'fail'
        paths=self.paths(4)
        for mode in ['bisect','split']:
            rejected=[]
            with patch('jumbo_helper.verification.compile_group',return_value=Compilation('pass',0,'')):
                result=optimize_async(paths,Reject(),['compiler'],initializer=mode,anneal=False,
                                      on_rejection=lambda g,status:rejected.append((g,status)))
            self.assertEqual(result['best_group_count'],4)
            self.assertEqual(result['compile_calls'],4)
            self.assertTrue(rejected)
            self.assertEqual(result['initialization']['fast_rejected'],len(rejected))


class CleanupSchedulingTests(unittest.TestCase):
    def test_free_slot_is_refilled_before_slow_job_finishes(self):
        paths=[Path(str(i)).resolve() for i in range(6)]
        groups=[tuple(paths[i:i+2]) for i in range(0,6,2)]
        third_started=threading.Event()
        def compile_(group,*args):
            if tuple(group)==groups[0]:
                if not third_started.wait(3):raise AssertionError('third job waited for slow first job')
            if tuple(group)==groups[2]:third_started.set()
            return Compilation('pass',0,'')
        completed=[]
        with patch('jumbo_helper.verification.compile_group',side_effect=compile_):
            verifier=AsyncVerifier(['compiler'],2,30,CompilerOnlyChecker())
            try:
                checks=RangeChecks(tuple((p,) for p in paths),verifier,lambda g:'pass',None,None)
                answers=checks.batch(groups,lambda i,ok:completed.append((i,ok)))
                self.assertEqual(answers,[True]*3)
                self.assertEqual(len(completed),3)
                self.assertLessEqual(verifier.peak_active,2)
            finally:verifier.close()

    def test_cleanup_reports_partial_progress_and_preserves_partition(self):
        paths=[Path(str(i)).resolve() for i in range(16)]
        snapshots=[]
        with patch('jumbo_helper.verification.compile_group',return_value=Compilation('pass',0,'')):
            result=optimize_async(paths,CompilerOnlyChecker(),['compiler'],initializer='split',
                                  anneal=False,workers=8,on_progress=snapshots.append)
        cleanup=[s for s in snapshots if s.get('cleanup_total',0)>1]
        self.assertTrue(any(0<s['cleanup_done']<s['cleanup_total'] for s in cleanup))
        self.assertEqual(result['best_groups'],[list(map(str,paths))])
        self.assertEqual(result['initialization']['cleanup_merges'],7)
        self.assertTrue(result['verified'])
