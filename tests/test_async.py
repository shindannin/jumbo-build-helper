from dataclasses import dataclass
from pathlib import Path
import json
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from jumbo_helper import Checker
from jumbo_helper.compiler import Compilation
from jumbo_helper.async_anneal import optimize_async


@dataclass
class Pred:
    status: str='pass'


class AsyncTests(unittest.TestCase):
    def test_failure_repair_preserves_other_provisional_groups(self):
        from jumbo_helper.async_anneal import split_failed_groups
        a,b,c,d=[Path('/tmp/repair')/str(i) for i in range(4)]
        repaired=split_failed_groups(((a,b),(c,d)),{(a,b):'fail'})
        self.assertEqual(repaired,((a,),(b,),(c,d)))
        self.assertEqual({p for group in repaired for p in group},{a,b,c,d})

    def test_failed_candidate_preserves_verified_groups_in_a_new_partition(self):
        paths=[Path('/tmp/async-repair')/str(i) for i in range(4)]
        class Fast:
            def check(self,group):return Pred()
        def compile_(group,*args):
            return Compilation('fail' if tuple(group)==tuple(paths[2:]) else 'pass',0,'')
        candidate=(tuple(paths[:2]),tuple(paths[2:]))
        snapshots=[]
        with patch('jumbo_helper.verification.compile_group',side_effect=compile_), patch(
                'jumbo_helper.async_anneal.neighbor',return_value=(candidate,'merge')):
            result=optimize_async(paths,Fast(),['compiler'],workers=2,iterations=1,max_compiles=6,on_progress=snapshots.append)
        self.assertEqual(result['best_group_count'],3)
        self.assertTrue(result['verified'])
        self.assertIn([str(p) for p in paths[:2]],result['best_groups'])
        self.assertNotIn([str(p) for p in paths[2:]],result['best_groups'])
        self.assertEqual(result['false_pass_count'],1)
        self.assertEqual(result['initial_group_count'],4)
        self.assertEqual(result['stats']['operations']['merge'],1)
        self.assertEqual(sum(result['stats']['operations'].values()),result['stats']['attempted'])
        self.assertEqual(snapshots[0]['best_groups'],4)
        self.assertEqual(snapshots[-1]['best_groups'],3)
        self.assertEqual(snapshots[-1]['attempted'],1)

    def test_parallel_initial_analysis_matches_serial(self):
        with tempfile.TemporaryDirectory() as directory:
            paths=[]
            for i in range(3):
                p=Path(directory)/f'{i}.cpp';p.write_text(f'int value{i};');paths.append(p)
            a,b=Checker(),Checker();a.prepare(paths);b.prepare(paths,workers=2)
            self.assertEqual(a.check(paths).status,b.check(paths).status)
            for p in paths:self.assertEqual(a.profiles[p].symbols,b.profiles[p].symbols)

    def test_concurrent_verification_keeps_search_running_and_records_false_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            paths=[Path(directory)/str(i) for i in range(5)]
            log=Path(directory)/'failures.jsonl'
            active=peak=0;lock=threading.Lock()
            class Fast:
                def check(self,group):return Pred()
            def compile_(group,*args):
                nonlocal active,peak
                with lock:active+=1;peak=max(peak,active)
                try:
                    time.sleep(.003)
                    status='fail' if paths[0] in group and paths[1] in group else 'pass'
                    return Compilation(status,.003,'collision' if status=='fail' else '')
                finally:
                    with lock:active-=1
            with patch('jumbo_helper.verification.compile_group',side_effect=compile_):
                result=optimize_async(paths,Fast(),['compiler','{source}'],workers=3,
                    seed=0,iterations=10000,seconds=2,max_compiles=100,failure_log=log)
            self.assertGreater(peak,1);self.assertLessEqual(peak,3)
            self.assertGreater(result['stats']['iterations_while_compiling'],0)
            self.assertTrue(result['verified'])
            self.assertTrue(all(not(str(paths[0]) in g and str(paths[1]) in g) for g in result['best_groups']))
            records=[json.loads(line) for line in log.read_text().splitlines()]
            self.assertGreater(len(records),0)
            self.assertEqual(result['false_pass_count'],len(records))
            self.assertTrue(all(r['prediction']['status']=='pass' and r['actual']['status']=='fail' for r in records))
            self.assertTrue(all(r['compiler']==['compiler','{source}'] for r in records))
            self.assertEqual(result['compile_calls'],len({tuple(r['sources']) for r in result['checks']}))

    def test_budget_never_returns_unverified_best(self):
        paths=[Path('/tmp/async-test')/str(i) for i in range(3)]
        class Fast:
            def check(self,group):return Pred()
        with patch('jumbo_helper.verification.compile_group',return_value=Compilation('pass',0,'')):
            result=optimize_async(paths,Fast(),['compiler'],workers=2,max_compiles=3)
        self.assertEqual(result['best_group_count'],3)
        self.assertEqual(result['stop_reason'],'compile_budget')

    def test_real_counterexample_saves_source_order_flags_and_dependency_hashes(self):
        from jumbo_helper import FastChecker
        from jumbo_helper.verification import AsyncVerifier
        with tempfile.TemporaryDirectory() as directory:
            a,b=[Path(directory)/name for name in ['a.cpp','b.cpp']]
            a.write_text('#define VALUE void\nint apple;')
            b.write_text('int VALUE;')
            checker=Checker();checker.prepare([a,b]);fast=FastChecker(checker)
            log=Path(directory)/'counterexamples.jsonl'
            v=AsyncVerifier(['clang++','-std=c++17','-c','{source}','-o','{object}'],2,5,30,fast,log)
            try:
                v.initial(((a,),(b,)))
                self.assertEqual(fast.check([a,b]).status,'pass')
                self.assertTrue(v.submit((a,b),predicted=True))
                while v.running:v.poll(block=True)
                record=json.loads(log.read_text())
                self.assertEqual(record['sources'],[str(a),str(b)])
                self.assertEqual(record['inputs'][0]['source'],a.read_text())
                self.assertIn(str(a),record['inputs'][0]['dependency_sha256'])
                self.assertEqual(record['actual']['status'],'fail')
                self.assertIn('error:',record['actual']['diagnostics'])
            finally:v.close()
