import io
import unittest
from contextlib import redirect_stdout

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
        for flag in ('--checker', '--resume', '--help-all'):
            self.assertIn(flag, short)
        for flag in ('--fast', '--repair-link', '--audit-rejections', '--end-temperature'):
            self.assertNotIn(flag, short)
            self.assertIn(flag, full)

    def test_advanced_options_still_parse_without_help_flag(self):
        args = parse_args(['--config', 'project.json', '--optimize', '--repair-link',
                           '--end-temperature', '0.05'])
        self.assertTrue(args.repair_link)
        self.assertEqual(args.end_temperature, 0.05)
