import contextlib
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from jumbo_helper.__main__ import main
from jumbo_helper.compiler import Compilation
from jumbo_helper.fast import Assessment
from jumbo_helper.progress import ProgressLog
from jumbo_helper.rejection_audit import RejectionAudit


class RejectingChecker:
    index_seconds=0
    def __init__(self, checker=None, *, macro_errors=False, contexts=None):self.checker=checker
    def check_status(self, paths):return 'fail'
    def check(self, paths):return Assessment('fail',('injected false rejection',),0,1,0,1000)


class RejectionAuditTests(unittest.TestCase):
    def test_bounded_samples_and_classification_are_durable(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(io.StringIO()):
            root=Path(directory);paths=[]
            for name in ['good','bad','timeout','extra']:
                p=root/(name+'.cpp');p.write_text('int value;');paths.append(p)
            audit=RejectionAudit(3,root/'audit.jsonl')
            for p in paths:
                audit.offer((p,),'fail');audit.offer((p,),'fail')
            sampled=[json.loads(line) for line in audit.logfile.read_text().splitlines()]
            self.assertEqual(len(sampled),3)
            self.assertTrue(all(r['classification']=='not_checked' for r in sampled))
            def compile_(group,*args):
                status={'good':'pass','bad':'fail','timeout':'timeout'}[group[0].stem]
                return Compilation(status,.1,'compiler detail')
            progress=ProgressLog(root/'run.log')
            try:
                with patch('jumbo_helper.rejection_audit.compile_group',side_effect=compile_):
                    result=audit.run(RejectingChecker(),['compiler','{source}'],2,60,progress)
            finally:progress.close()
            for name in ['false_rejection','confirmed_rejection','inconclusive']:self.assertEqual(result[name],1)
            records=[json.loads(line) for line in audit.logfile.read_text().splitlines()]
            checked=[r for r in records if r['event']=='checked']
            self.assertEqual(len(checked),3)
            self.assertTrue(all(r['prediction']['reasons']==['injected false rejection'] for r in checked))
            self.assertTrue(all(r['actual']['diagnostics']=='compiler detail' for r in checked))
            self.assertTrue(all(r['inputs'][0]['source']=='int value;' for r in checked))

    def test_cli_finds_false_rejection_without_changing_verified_best(self):
        compiler=shutil.which('clang++')
        if not compiler:self.skipTest('Clang required')
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(io.StringIO()):
            root=Path(directory)
            for i in range(2):(root/f'{i}.cpp').write_text(f'int value{i};')
            config=root/'config.json'
            config.write_text(json.dumps({'sources':['0.cpp','1.cpp'],'analyzer':[compiler],
                'compiler':{'kind':'clang','executable':compiler}}))
            result_file=root/'result.json';audit_file=root/'audit.jsonl'
            argv=['helper','--config',str(config),'--optimize','--compile-only','--iterations','100',
                  '--audit-rejections','1','--audit-log',str(audit_file),'--log-file',str(root/'run.log'),
                  '--result-file',str(result_file)]
            with patch.object(sys,'argv',argv),patch('jumbo_helper.__main__.FastChecker',RejectingChecker):
                self.assertEqual(main(),0)
            result=json.loads(result_file.read_text(encoding='utf-8'))
            self.assertTrue(result['verified'])
            self.assertEqual(result['best_group_count'],2)
            self.assertEqual(result['compile_calls'],2)
            self.assertEqual(result['rejection_audit']['compile_calls'],1)
            self.assertEqual(result['rejection_audit']['false_rejection'],1)
            checked=[json.loads(line) for line in audit_file.read_text(encoding='utf-8').splitlines() if json.loads(line)['event']=='checked']
            self.assertEqual(checked[0]['actual']['status'],'pass')
            self.assertTrue(checked[0]['inputs'][0]['dependency_sha256'])
