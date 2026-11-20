import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from jumbo_helper.conflicts import explain_conflicts
from jumbo_helper.compiler import compile_group, compile_source
from jumbo_helper.config import compiler_command, warning_policy
from jumbo_helper.async_anneal import optimize_async
from jumbo_helper.config import CompilerOnlyChecker
from jumbo_helper.__main__ import main


class WarningPolicyTests(unittest.TestCase):
    def test_defaults_overrides_and_custom_commands(self):
        for kind,flag in [('msvc','/we4005'),('clang','-Werror=macro-redefined')]:
            self.assertIn(flag,compiler_command({'kind':kind}))
            self.assertNotIn(flag,compiler_command({'kind':kind},macro_redefinition='default'))
        self.assertIn('-Werror',compiler_command({'kind':'gcc'},warnings_as_errors=True))
        self.assertIn('/WX',compiler_command({'kind':'msvc'},warnings_as_errors=True))
        self.assertNotIn('/WX',compiler_command({'kind':'msvc','warnings_as_errors':True},warnings_as_errors=False))
        raw=['wrapper','{source}']
        self.assertEqual(compiler_command(raw),raw)
        with self.assertRaises(ValueError):compiler_command(raw,warnings_as_errors=True)
        with self.assertRaises(ValueError):compiler_command({'kind':'gcc'},macro_redefinition='error')
        with self.assertRaises(ValueError):warning_policy({'warnings_as_errors':'false'})

    def test_cli_policy_is_recorded_without_compiling(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'a.cpp').write_text('int a;')
            config=root/'config.json';config.write_text(json.dumps({'sources':['a.cpp'],'compiler':{'kind':'msvc'}}))
            out=io.StringIO()
            with contextlib.redirect_stdout(out), patch.object(sys,'argv',['helper','--config',str(config),'--print-config','--checker','compiler','--warnings-as-errors','--macro-redefinition','default']):
                self.assertEqual(main(),0)
            result=json.loads(out.getvalue())
            self.assertEqual(result['warning_policy']['added_flags'],['/WX'])
            self.assertEqual(result['verification_scope'],'configured_compile_only')

    def native(self,kind,binary):
        if not binary:self.skipTest(kind+' unavailable')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);a=root/'a.cpp';b=root/'b.cpp'
            a.write_text('#define LOCAL_VALUE 1\nint a(){return LOCAL_VALUE;}\n')
            b.write_text('#define LOCAL_VALUE 2\nint b(){return LOCAL_VALUE;}\n')
            config={'kind':kind,'executable':binary}
            relaxed=compiler_command(config,macro_redefinition='default')
            result=compile_group([a,b],relaxed)
            self.assertEqual(result.status,'pass',result.diagnostics)
            self.assertTrue(result.diagnostics)
            strict=compiler_command(config,warnings_as_errors=kind=='gcc')
            for p in [a,b]:
                r=compile_source(p,strict);self.assertEqual(r.status,'pass',r.diagnostics)
            r=compile_group([a,b],strict);self.assertEqual(r.status,'fail',r.diagnostics)
            result=optimize_async([a,b],CompilerOnlyChecker(),strict,initializer='split',anneal=False)
            self.assertTrue(result['verified'])
            self.assertEqual(result['best_group_count'],2)
            cases=explain_conflicts(result)
            self.assertEqual(len(cases),1)
            self.assertEqual(cases[0]['singleton_status'],['pass','pass'])
            self.assertEqual(cases[0]['final_group_indices'],[0,1])
            self.assertIn('#define LOCAL_VALUE 2',[loc['code'] for loc in cases[0]['locations']])
            # All-warning policy also rejects an unrelated explicit warning.
            other=root/'other.cpp'
            other.write_text('#if defined(_MSC_VER) && !defined(__clang__)\n#pragma warning(1:4101)\nint f(){int unused;return 0;}\n#else\n#warning intentional test warning\nint f(){return 0;}\n#endif\n')
            r=compile_source(other,compiler_command(config,warnings_as_errors=True))
            self.assertEqual(r.status,'fail',r.diagnostics)

    def test_clang(self):
        self.native('clang',shutil.which('clang++') or shutil.which('clang++-18'))

    def test_gcc(self):
        self.native('gcc',shutil.which('g++') or shutil.which('g++-13'))

    def test_msvc(self):
        self.native('msvc',shutil.which('cl.exe') if os.name=='nt' else None)
