import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from jumbo_helper.__main__ import main, run_steps
from jumbo_helper.cli import parse_args


class CliHelpTests(unittest.TestCase):
    def help_text(self, flag):
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit) as exit_status:
            parse_args([flag])
        self.assertEqual(exit_status.exception.code, 0)
        return output.getvalue()

    def test_common_and_full_help(self):
        short = self.help_text('--help')
        full = self.help_text('--help-all')
        for flag in ('--checker', '--resume', '--help-all', '--compile-only', 'final_build.consumer'):
            self.assertIn(flag, short)
        for flag in ('--fast', '--repair-link', '--audit-rejections', '--end-temperature'):
            self.assertNotIn(flag, short)
            self.assertIn(flag, full)

    def test_advanced_options_still_parse_without_help_flag(self):
        args = parse_args(['--config', 'project.json', '--optimize', '--repair-link',
                           '--end-temperature', '0.05'])
        self.assertTrue(args.repair_link)
        self.assertEqual(args.end_temperature, 0.05)

    def test_final_verification_defaults_and_overrides(self):
        base = ['--config', 'project.json', '--optimize']
        for flags, repair, fast, build in [
                ([], True, True, True), (['--resume','result.json'], True, True, True),
                (['--repair-link-fast'], True, True, True), (['--repair-link'], True, False, True),
                (['--final-build'], False, False, True), (['--compile-only'], False, False, False),
                (['--repair-link-risk'], True, True, True), (['--compile-only','--repair-link-risk'], False, False, False)]:
            with self.subTest(flags=flags):
                args = parse_args(base + flags)
                self.assertEqual((args.repair_link, args.repair_link_fast), (repair, fast))
                steps = run_steps(args, False)
                self.assertEqual('Repairing duplicate link symbols' in steps, repair)
                self.assertEqual('Building library and consumer' in steps, build)
        for flags in (['--repair-link'], ['--repair-link-fast'], ['--final-build'], ['--resume','result.json','--link-log','log']):
            with self.subTest(flags=flags), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                parse_args(base + ['--compile-only', *flags])

    def test_missing_link_inputs_stop_before_build_or_analysis(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg = base/'config.json'
            (base/'a.cpp').touch()
            (base/'lib.vcxproj').touch()
            for fields, messages in [
                    ({}, ['final_build.project', 'final_build.consumer', '--compile-only']),
                    ({'final_build':{'project':'lib.vcxproj'}}, ['final_build.consumer']),
                    ({'final_build':{'project':'lib.vcxproj','consumer':'lib.vcxproj'}},
                     ['final_build.consumer', 'EXE/DLL', 'final_build.project']),
                    ({'final_build':{'project':'lib.vcxproj','consumer':'missing.vcxproj'}},
                     ['invalid final_build.consumer', str(base/'missing.vcxproj')])]:
                cfg.write_text(json.dumps({'sources':['a.cpp'], **fields}))
                error = io.StringIO()
                argv = ['jbh','--config',str(cfg),'--optimize','--log-file',str(base/'run.log')]
                with self.subTest(fields=fields), patch.object(sys,'argv',argv), redirect_stderr(error), \
                        patch('subprocess.Popen',side_effect=AssertionError('unexpected process')):
                    self.assertEqual(main(), 2)
                    for message in messages:
                        self.assertIn(message, error.getvalue())

    def test_print_config_shows_link_inputs_and_plan_without_building(self):
        cfg = Path(__file__).resolve().parents[1]/'examples'/'msvc.json'
        output = io.StringIO()
        with patch.object(sys,'argv',['jbh','--config',str(cfg),'--optimize','--print-config']), \
                redirect_stdout(output), patch('subprocess.Popen',side_effect=AssertionError('unexpected process')):
            self.assertEqual(main(), 0)
        data = json.loads(output.getvalue())
        self.assertTrue(data['repair_link'])
        self.assertEqual(data['final_build']['consumer'], str(cfg.parent/'vc'/'App.vcxproj'))
        self.assertIn('Repairing duplicate link symbols', data['steps'])
        self.assertEqual(data['verification_scope'], 'configured_vcxproj_lib_and_consumer_link')
