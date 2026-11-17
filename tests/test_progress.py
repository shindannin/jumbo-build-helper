import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from jumbo_helper.__main__ import main
from jumbo_helper.compiler import Compilation, compile_source


class ProgressTests(unittest.TestCase):
    def run_cli(self, status):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            source=root/'broken.cpp';source.write_text('int value;')
            config=root/'config.json'
            config.write_text(json.dumps({'sources':['broken.cpp'],'compiler':{'kind':'msvc'}}))
            log=root/'run.log'
            stdout,stderr=io.StringIO(),io.StringIO()
            def compile(*args):
                time.sleep(.08)
                return Compilation(status,.08,'error C2065: missing_name' if status=='fail' else 'compiler warning example')
            argv=['helper','--config',str(config),'--checker','compiler','--optimize',
                  '--log-file',str(log),'--progress-interval','.02']
            with patch.object(sys,'argv',argv), patch('jumbo_helper.verification.compile_group',side_effect=compile), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code=main()
            return code,stdout.getvalue(),stderr.getvalue(),log.read_text(encoding='utf-8')

    def test_success_progress_does_not_corrupt_json(self):
        code,stdout,stderr,log=self.run_cli('pass')
        self.assertEqual(code,0)
        self.assertTrue(json.loads(stdout)['verified'])
        for marker in ['COMPILE START','COMPILE PASS','WORKING','DONE','compiler warning example']:
            self.assertIn(marker,stderr)
            self.assertIn(marker,log)

    def test_initial_failure_keeps_sources_and_diagnostics(self):
        code,stdout,stderr,log=self.run_cli('fail')
        self.assertEqual(code,2)
        self.assertEqual(stdout,'')
        for marker in ['COMPILE FAIL','broken.cpp','error C2065: missing_name','ERROR']:
            self.assertIn(marker,stderr)
            self.assertIn(marker,log)

    def test_timeout_retains_partial_compiler_output(self):
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'a.cpp';source.write_text('int value;')
            error=subprocess.TimeoutExpired('cl.exe',1,output=b'partial stdout',stderr=b'partial stderr')
            with patch('jumbo_helper.compiler.subprocess.run',side_effect=error):
                result=compile_source(source,['cl.exe','{source}'])
            self.assertEqual(result.status,'timeout')
            self.assertIn('partial stdout',result.diagnostics)
            self.assertIn('partial stderr',result.diagnostics)

    def test_analysis_failure_is_logged_before_abort(self):
        from jumbo_helper.checker import Checker, PreparationError
        for workers in [1,2]:
            # Missing executable exercises actual sequential/process-pool failure handling.
            with tempfile.TemporaryDirectory() as directory:
                source=Path(directory)/'a.cpp';source.write_text('int value;')
                failures=[]
                with self.assertRaises(PreparationError):
                    Checker(['nonexistent-jbh-analyzer']).prepare([source],workers=workers,
                        on_error=lambda path,exc:failures.append((path,str(exc))))
                self.assertEqual(failures[0][0],source.resolve())
                self.assertIn('nonexistent-jbh-analyzer',failures[0][1])
