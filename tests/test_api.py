import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from jumbo_helper import Checker, PreparationError
from jumbo_helper.compiler import compile_group


class ContractTests(unittest.TestCase):
    def test_preparation_failure_is_not_a_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'bad.cpp'
            source.write_text('this is not C++;')
            with self.assertRaises(PreparationError):
                Checker().prepare([source])

    def test_analyzer_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'empty.cpp'
            source.touch()
            with self.assertRaises(PreparationError):
                Checker([str(Path(tmp) / 'missing-compiler')]).prepare([source])

    def test_unprepared_source_never_starts_compiler(self):
        with patch('subprocess.run', side_effect=AssertionError('unexpected process')):
            with self.assertRaises(ValueError):
                Checker().check([Path('/tmp/not-prepared.cpp')])
            with self.assertRaises(ValueError):
                Checker().check([])

    def test_timeout_is_not_compile_failure(self):
        with patch('subprocess.run', side_effect=subprocess.TimeoutExpired('compiler', 1)):
            self.assertEqual(compile_group([], ['compiler', '{source}']).status, 'timeout')

    def test_process_error_is_not_compile_failure(self):
        with patch('subprocess.run', side_effect=FileNotFoundError('compiler missing')):
            self.assertEqual(compile_group([], ['compiler', '{source}']).status, 'error')

    def test_source_placeholder_required(self):
        with self.assertRaises(ValueError):
            compile_group([], ['compiler'])

    def test_command_is_argv_not_shell(self):
        with tempfile.TemporaryDirectory(prefix='jbh space ') as tmp:
            source = Path(tmp) / 'source with spaces.cpp'
            source.write_text('int value;')
            with patch('subprocess.run', return_value=subprocess.CompletedProcess([], 0, '', '')) as run:
                result = compile_group([source], ['compiler', '{source}', '-o', '{object}', '$(not-a-command)'])
                self.assertEqual(result.status, 'pass')
                argv = run.call_args.args[0]
                self.assertIsInstance(argv, list)
                self.assertEqual(argv[-1], '$(not-a-command)')
                self.assertNotIn('shell', run.call_args.kwargs)

    def test_cli_order_and_comparison(self):
        with tempfile.TemporaryDirectory(prefix='jbh cli ') as tmp:
            base = Path(tmp)
            (base / 'a.cpp').write_text('static int f();')
            (base / 'b.cpp').write_text('extern int f();')
            config = base / 'config.json'
            config.write_text(json.dumps({
                'sources': ['a.cpp', 'b.cpp'],
                'groups': [['a.cpp', 'b.cpp'], ['b.cpp', 'a.cpp']],
                'analyzer': ['clang++', '-std=c++17'],
                'compiler': ['clang++', '-std=c++17', '-c', '{source}', '-o', '{object}'],
            }))
            result = subprocess.run(['python3', '-m', 'jumbo_helper', '--config', str(config), '--compare'], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            self.assertEqual([r['prediction']['status'] for r in data['results']], ['pass', 'fail'])
            self.assertTrue(all(r['matches'] for r in data['results']))


if __name__ == '__main__':
    unittest.main()
