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
from jumbo_helper.progress import ProgressLog


class ProgressTests(unittest.TestCase):
    def test_live_console_suppresses_success_but_displays_errors(self):
        class Terminal(io.StringIO):
            def isatty(self):return True
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(Terminal()) as screen:
            path=Path(directory)/'run.log'
            log=ProgressLog(path,interval=60,console='live',workers=12)
            try:
                log.set_plan(['Reading configuration', 'Verifying initial groups'])
                log.enter_step('Verifying initial groups')
                log.phase('initial verification: 2 sources')
                log.event({'event':'compile_start','sources':['a.cpp']})
                log._render(force=True)
                self.assertIn('[step 2/2]',screen.getvalue())
                self.assertIn('run=1/12',screen.getvalue())
                self.assertNotIn('\n',screen.getvalue())
                log.write(f'RUN DIRECTORY {directory}')
                self.assertIn(f'RUN DIRECTORY {directory}\n',screen.getvalue())
                self.assertFalse(log.finished)
                log.event({'event':'compile_end','sources':['a.cpp'],'status':'fail',
                           'seconds':1,'diagnostics':'error C2065: full diagnostic\nsecond line'})
                log._render(force=True)
                self.assertIn('fail=1',screen.getvalue())
                self.assertIn('error C2065',screen.getvalue())
                self.assertIn('a.cpp',screen.getvalue())
                self.assertFalse(log.finished)
                self.assertIn('error C2065',path.read_text(encoding='utf-8'))
                log.event({'event':'compile_end','sources':['b.cpp'],'status':'pass','seconds':1,'diagnostics':'success detail'})
                self.assertNotIn('success detail',screen.getvalue())
                self.assertIn('success detail',path.read_text(encoding='utf-8'))
                log.write('DONE verified=True')
                self.assertIn('DONE verified=True\n',screen.getvalue())
            finally:log.close()

    def test_stall_report_survives_before_close_and_samples_once_per_quiet_period(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()):
            root = Path(tmp)
            log = ProgressLog(root/'run.log', interval=60, link_report=True)
            try:
                log.phase('final build: consumer test')
                log._report_silence(log.last_activity + 61)
                log._report_silence(log.last_activity + 120)
                text = next(root.glob('run.link-*.log')).read_text(encoding='utf-8')
                self.assertEqual(text.count('LINK WAIT'), 1)
                self.assertIn('caller=', text)
                self.assertIn('LINK ENV', text)
                log.write('COMPILE ERROR linker unavailable')
                self.assertIn('linker unavailable', next(root.glob('run.link-*.log')).read_text(encoding='utf-8'))
            finally:
                log.close()

    def test_consumer_parallelism_precedes_long_build_detail(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()) as screen:
            log = ProgressLog(Path(tmp)/'run.log', workers=24)
            try:
                log.phase('final build: consumer attempt=1 App.vcxproj compile_jobs=24')
                log.task_detail('long_file_name' * 20)
                log._render(force=True)
                self.assertIn('\rcl=?/24 ', screen.getvalue())
                log.build_count = 5
                log._render(force=True)
                self.assertIn('\rcl=5/24 ', screen.getvalue())
            finally:
                log.close()

    def test_consumer_progress_counts_distinct_announced_inputs_and_link_phase(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()):
            path = Path(tmp)/'consumer.log'
            log = ProgressLog(Path(tmp)/'run.log', interval=60)
            try:
                log.phase('final build: consumer attempt=2 App.vcxproj')
                path.with_suffix('.inputs').write_text('C:/src/a.cpp\nC:/src/b.cpp\n', encoding='utf-8-sig')
                log.watch_build_log(path, attempt=2)
                path.write_bytes(b'  a.cpp\r\n  a.cpp\r\ncl.exe /c b.cpp\r\n  b.cp')
                log._observe_build_log()
                self.assertIn('consumer/compile seen=1/2', log._build_status())
                with path.open('ab') as out:
                    out.write(b'p\r\n')
                path.with_suffix('.linking').touch()
                log._observe_build_log()
                self.assertIn('consumer/link seen=2/2', log._build_status())
                self.assertIn('try=2', log._build_status())
            finally:
                log.close()

    def test_unterminated_long_build_line_does_not_become_a_source(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()):
            build = Path(tmp)/'consumer.log'
            build.with_suffix('.inputs').write_text('C:/src/a.cpp\n', encoding='utf-8')
            log = ProgressLog(Path(tmp)/'run.log', interval=60)
            try:
                log.watch_build_log(build)
                build.write_bytes(b'x' * 100000)
                log._observe_build_log()
                self.assertFalse(log.build_fragment)
                with build.open('ab') as stream:
                    stream.write(b'a.cpp\n')
                log._observe_build_log()
                self.assertFalse(log.build_seen)
                with build.open('ab') as stream:
                    stream.write(b'a.cpp\n')
                log._observe_build_log()
                self.assertEqual(len(log.build_seen), 1)
            finally:
                log.close()

    def test_msbuild_heartbeat_reports_growth_and_silence(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()):
            path = Path(tmp) / 'run.log'
            build = Path(tmp) / 'project.log'
            log = ProgressLog(path, interval=0.03)
            try:
                log.phase('final build: project attempt=2 Engine.vcxproj')
                log.watch_build_log(build)
                build.write_text('compiling example.cpp\n', encoding='utf-8')
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    lines = [line for line in path.read_text().splitlines() if 'example.cpp' in line]
                    if any('updates=+0' in line for line in lines):
                        break
                    time.sleep(0.02)
                self.assertTrue(any('updates=+1' in line and 'log_bytes=' in line for line in lines))
                self.assertTrue(any('updates=+0' in line and 'last_change=' in line for line in lines))
            finally:
                log.close()

    def test_bars_use_phase_work_and_search_budget_not_solution_quality(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(io.StringIO()):
            log=ProgressLog(Path(directory)/'run.log',interval=60)
            try:
                log.set_totals(8,20)
                log.phase('Clang preparation: 20 sources')
                log.analysis_completed(5)
                self.assertEqual(log._bar(time.monotonic()),('[##--------]  25%',' 5/20'))
                log.phase('initial verification: 8 groups')
                log.completed=4
                self.assertEqual(log._bar(time.monotonic()),('[#####-----]  50%',' 4/8'))
                log.phase('annealing: initial best=8 groups')
                log.update_search({'current_groups':1,'best_groups':8,'attempted':25,
                                   'iteration_limit':100,'search_limit_seconds':10,'search_elapsed_seconds':5})
                self.assertIn('50%',log._bar(log.search_updated)[0])
                log.phase('waiting for candidate verification')
                self.assertIn('--%',log._bar(time.monotonic())[0])
                log.phase('greedy initialization: 4 items')
                log.update_search({'current_groups':3,'best_groups':3,'attempted':0,
                                   'greedy_done':2,'greedy_total':4,'greedy_groups':1})
                self.assertEqual(log._bar(time.monotonic()),('[#####-----]  50%',' files=2/4'))
                for method in ['bisect','split']:
                    log.phase(method+' initialization: 4 items')
                    self.assertEqual(log._bar(time.monotonic()),('[#####-----]  50%',' files=2/4'))
                log.phase('split cleanup: verifying adjacent merges')
                self.assertIn('--%',log._bar(time.monotonic())[0])
                log.update_search({'current_groups':8,'best_groups':8,'attempted':0,
                                   'greedy_groups':8,'cleanup_round':2,'cleanup_pass':1,
                                   'cleanup_done':2,'cleanup_total':4,
                                   'cleanup_merges':3,'cleanup_pass_merges':1})
                bar,detail=log._bar(time.monotonic())
                self.assertIn('50%',bar)
                self.assertIn('r=2.1 pairs=2/4 merged=4',detail)
            finally:log.close()

    def test_redirected_live_mode_uses_plain_log(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(io.StringIO()) as screen:
            log=ProgressLog(Path(directory)/'run.log',console='live')
            try:log.write('example diagnostic')
            finally:log.close()
            self.assertIn('example diagnostic\n',screen.getvalue())
            self.assertNotIn('\r',screen.getvalue())

    def test_heartbeat_distinguishes_provisional_and_verified_groups(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(io.StringIO()) as stderr:
            log=ProgressLog(Path(directory)/'run.log',interval=.01)
            try:
                log.update_search({'initial_groups':100,'current_groups':2,'best_groups':7,
                                   'attempted':123,'accepted':45,'temperature':.2})
                deadline=time.monotonic()+2
                while 'best(verified)=7' not in stderr.getvalue() and time.monotonic()<deadline:
                    time.sleep(.01)
            finally:log.close()
            text=stderr.getvalue()
            for marker in ['initial=100','current(provisional)=2','best(verified)=7','neighbors=123']:
                self.assertIn(marker,text)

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
            argv=['helper','--config',str(config),'--checker','compiler','--optimize','--compile-only',
                  '--log-file',str(log),'--progress-interval','.02']
            with patch.object(sys,'argv',argv), patch('jumbo_helper.verification.compile_group',side_effect=compile), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code=main()
            return code,stdout.getvalue(),stderr.getvalue(),log.read_text(encoding='utf-8')

    def test_success_progress_does_not_corrupt_json(self):
        code,stdout,stderr,log=self.run_cli('pass')
        self.assertEqual(code,0)
        self.assertTrue(json.loads(stdout)['verified'])
        result=json.loads(stdout)
        self.assertEqual(result['initial_group_count'],1)
        self.assertEqual(sum(result['stats']['operations'].values()),result['stats']['attempted'])
        self.assertGreaterEqual(result['run_seconds'],result['baseline_seconds'])
        for marker in ['[step 2/4] COMPILE START','[step 3/4] PHASE annealing:',
                       '[step 4/4] DONE','COMPILE PASS','Compiling initial groups','DONE','compiler warning example',
                       'initial=1 -> final(verified)=1','attempted=0','initial=1, candidates=0',
                       'SA SETTINGS','Stop reason: one_group','Wall time:']:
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
