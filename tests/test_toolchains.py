from concurrent.futures import ThreadPoolExecutor
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from jumbo_helper.__main__ import main
from jumbo_helper.compiler import compile_group, compile_source
from jumbo_helper.config import compiler_command
from jumbo_helper.dependencies import parse_dependencies


class ToolchainTests(unittest.TestCase):
    def test_windows_and_escaped_make_dependencies(self):
        self.assertEqual(parse_dependencies('jbh: C:\\src\\file.cpp C:/Program\\ Files/SDK/a.h C\\:/x/b.h\\\n q\\#r.h cash$$.h\n'),
                         [r'C:\src\file.cpp','C:/Program Files/SDK/a.h','C:/x/b.h','q#r.h','cash$.h'])

    def test_msvc_jobs_have_separate_outputs_and_preserve_arguments(self):
        command=compiler_command({'kind':'msvc','executable':'C:/VS Tools/cl.exe',
                                  'flags':['/Zi','/Iinclude with spaces','/DVALUE=hello world']})
        calls=[]
        def invoke(argv,**kwargs):
            self.assertNotIn('shell',kwargs)
            self.assertIn('/Iinclude with spaces',argv)
            self.assertIn('/DVALUE=hello world',argv)
            source=Path(argv[argv.index('/TP')+1])
            obj=Path(next(a[3:] for a in argv if a.startswith('/Fo')))
            pdb=Path(next(a[3:] for a in argv if a.startswith('/Fd')))
            self.assertTrue(source.is_file())
            self.assertEqual(obj.parent,pdb.parent)
            calls.append((obj,pdb))
            return subprocess.CompletedProcess(argv,0,'','')
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'input.cpp';p.write_text('int value;')
            with patch('jumbo_helper.compiler.subprocess.run',side_effect=invoke):
                with ThreadPoolExecutor(max_workers=8) as pool:
                    results=list(pool.map(lambda _:compile_group([p],command),range(8)))
        self.assertTrue(all(r.status=='pass' for r in results))
        self.assertEqual(len({p for _,p in calls}),8)
        self.assertEqual(len({o for o,_ in calls}),8)


    def test_custom_msvc_pdb_isolation_with_response_and_environment(self):
        paths=[]
        def invoke(argv,**kwargs):
            self.assertIn('@build.rsp',argv)
            self.assertNotIn('shared.pdb',argv)
            pdb=argv[-1]
            self.assertTrue(pdb.startswith('/Fd'))
            self.assertTrue(kwargs['env']['_CL_'].endswith('"'+pdb+'"'))
            self.assertIn('/DKEEP=1',kwargs['env']['_CL_'])
            paths.append(pdb)
            return subprocess.CompletedProcess(argv,0,'','')
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'a.cpp';source.write_text('int a;')
            command=['cl.exe','@build.rsp','/Fd','shared.pdb','/c','{source}','/Fo{object}']
            with patch.dict(os.environ,{'_CL_':'/DKEEP=1 /Fdshared-env.pdb'}), patch('jumbo_helper.compiler.subprocess.run',side_effect=invoke):
                with ThreadPoolExecutor(max_workers=8) as pool:
                    results=list(pool.map(lambda _:compile_group([source],command),range(8)))
        self.assertTrue(all(r.status=='pass' for r in results))
        self.assertEqual(len(set(paths)),8)

    def test_real_msvc_custom_debug_command_parallel(self):
        compiler=shutil.which('cl.exe')
        if os.name!='nt' or not compiler:self.skipTest('requires Windows developer prompt')
        with tempfile.TemporaryDirectory(prefix='jbh pdb ') as directory:
            root=Path(directory);source=root/'a.cpp';source.write_text('int f(){return 42;}')
            shared=root/'shared.pdb'
            rsp=root/'flags.rsp';rsp.write_text('/Zi /Fd"'+str(shared)+'"')
            command=[compiler,'/nologo','@'+str(rsp),'/c','{source}','/Fo{object}']
            with patch.dict(os.environ,{'_CL_':'/Fd"'+str(shared)+'"'}):
                with ThreadPoolExecutor(max_workers=8) as pool:
                    results=list(pool.map(lambda _:compile_group([source],command),range(24)))
            self.assertTrue(all(r.status=='pass' for r in results), '\n'.join(r.diagnostics for r in results if r.status!='pass'))
            self.assertFalse(shared.exists())

    def test_custom_workdir_is_temporary_even_for_original_source(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'input.cpp';p.write_text('int value;')
            def invoke(argv,**kwargs):
                self.assertNotEqual(Path(argv[2]),p.parent)
                self.assertEqual(Path(argv[2]),Path(argv[3]).parent)
                return subprocess.CompletedProcess(argv,0,'','')
            with patch('jumbo_helper.compiler.subprocess.run',side_effect=invoke):
                self.assertEqual(compile_source(p,['wrapper','{source}','{workdir}','{object}']).status,'pass')

    def test_print_config_resolves_paths_without_starting_compilers(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'a.cpp').write_text('int value;')
            config=root/'config.json'
            config.write_text(json.dumps({'sources':['a.cpp'],'working_directory':'.','compiler':{'kind':'msvc'}}))
            output=io.StringIO();before=Path.cwd()
            with patch.object(sys,'argv',['helper','--config',str(config),'--checker','compiler','--print-config']), contextlib.redirect_stdout(output), patch('subprocess.run',side_effect=AssertionError('unexpected process')):
                self.assertEqual(main(),0)
            result=json.loads(output.getvalue())
            self.assertIsNone(result['analyzer'])
            self.assertEqual(result['working_directory'],str(root.resolve()))
            self.assertEqual(result['compiler'][0],'cl.exe')
            self.assertEqual(Path.cwd(),before)

    def test_cross_family_flags_are_not_silently_reused(self):
        with self.assertRaises(ValueError):
            compiler_command({'kind':'gcc','flags':['-O2']},kind='msvc')

    def run_native_compiler(self,kind,executable):
        with tempfile.TemporaryDirectory(prefix='jbh toolchain ') as directory:
            root=Path(directory);work=root/'work';work.mkdir();(work/'include').mkdir()
            (work/'include'/'value.h').write_text('#pragma once\n#include <vector>\n#ifndef EXPECTED\n#error missing build flag\n#endif\n')
            for name,value in [('a',1),('b',2),('c',3)]:
                (root/(name+'.cpp')).write_text('#include <value.h>\n'+('static int collision='+str(value)+';' if name!='c' else 'int distinct(){std::vector<int> v{1,2}; return v[0];}'))
            flags=['/std:c++17','/DEXPECTED=1','/Iinclude'] if kind=='msvc' else ['-std=c++17','-DEXPECTED=1','-Iinclude']
            config=root/'config.json';config.write_text(json.dumps({'sources':['a.cpp','b.cpp','c.cpp'],
                'working_directory':'work','compiler':{'kind':kind,'executable':executable,'flags':flags},
                'analyzer':['this-clang-does-not-exist']}))
            result_path=root/'result'/'result.json';export=root/'jumbo';log=root/'failures.jsonl';before=Path.cwd()
            argv=['helper','--config',str(config),'--checker','compiler','--optimize','--compile-only','--jobs','8',
                  '--iterations','2000','--search-seconds','1','--output-dir',str(export),
                  '--failure-log',str(log),'--result-file',str(result_path)]
            with patch.object(sys,'argv',argv), patch('jumbo_helper.__main__.Checker',side_effect=AssertionError('Clang must not be used')):
                self.assertEqual(main(),0)
            self.assertEqual(Path.cwd(),before)
            result=json.loads(result_path.read_text(encoding='utf-8'))
            self.assertTrue(result['verified'])
            self.assertEqual(result['best_group_count'],2)
            self.assertFalse(result['approximate_checker_used'])
            self.assertEqual(result['false_pass_count'],0)
            self.assertFalse(log.exists())
            resumed_path=root/'resumed.json'
            resume_argv=['helper','--config',str(config),'--checker','compiler','--optimize','--compile-only','--jobs','8',
                         '--resume',str(result_path),'--anneal','off','--result-file',str(resumed_path)]
            with patch.object(sys,'argv',resume_argv):
                self.assertEqual(main(),0)
            resumed=json.loads(resumed_path.read_text(encoding='utf-8'))
            self.assertTrue(resumed['verified'])
            self.assertEqual(resumed['initial_group_count'],2)
            self.assertEqual(resumed['compile_calls'],2)
            self.assertEqual(resumed['best_groups'],result['best_groups'])
            greedy_path=root/'greedy.json'
            greedy_argv=['helper','--config',str(config),'--checker','compiler','--optimize','--compile-only','--jobs','8',
                         '--initializer','greedy','--anneal','off','--result-file',str(greedy_path)]
            with patch.object(sys,'argv',greedy_argv):
                self.assertEqual(main(),0)
            greedy=json.loads(greedy_path.read_text(encoding='utf-8'))
            self.assertTrue(greedy['verified'])
            self.assertEqual(greedy['best_group_count'],2)
            self.assertEqual(greedy['stats']['attempted'],0)
            self.assertFalse(greedy['settings']['anneal'])
            for method in ['bisect','split']:
                method_path=root/(method+'.json')
                method_argv=greedy_argv.copy()
                method_argv[method_argv.index('greedy')]=method
                method_argv[method_argv.index(str(greedy_path))]=str(method_path)
                with patch.object(sys,'argv',method_argv):self.assertEqual(main(),0)
                initialized=json.loads(method_path.read_text(encoding='utf-8'))
                self.assertTrue(initialized['verified'])
                self.assertEqual(initialized['best_group_count'],2)
                self.assertEqual(initialized['stats']['attempted'],0)
                if method=='split':
                    self.assertEqual(initialized['initial_compile_calls'],0)
                    self.assertEqual(initialized['compile_calls'],6)
            # No upfront singleton checks: two compatible sources finish in one compile.
            compatible=root/'compatible.json'
            compatible_data=json.loads(config.read_text());compatible_data['sources']=['a.cpp','c.cpp']
            compatible.write_text(json.dumps(compatible_data))
            one_path=root/'one-compile.json'
            one_argv=['helper','--config',str(compatible),'--checker','compiler','--optimize','--compile-only',
                      '--initializer','split','--result-file',str(one_path)]
            with patch.object(sys,'argv',one_argv):self.assertEqual(main(),0)
            one=json.loads(one_path.read_text(encoding='utf-8'))
            self.assertTrue(one['verified'])
            self.assertEqual(one['compile_calls'],3)
            self.assertTrue(all(not({str(root/'a.cpp'),str(root/'b.cpp')}<=set(g)) for g in result['best_groups']))
            os.chdir(work)
            try:
                for source in export.glob('jumbo_*.cpp'):
                    self.assertEqual(compile_source(source,compiler_command({'kind':kind,'executable':executable,'flags':flags})).status,'pass')
            finally:os.chdir(before)

    def test_real_gcc_without_clang(self):
        compiler=shutil.which('g++') or shutil.which('g++-13')
        if not compiler:self.skipTest('GCC C++ compiler not installed')
        self.run_native_compiler('gcc',compiler)

    def test_real_msvc_without_clang(self):
        compiler=shutil.which('cl.exe')
        if os.name!='nt' or not compiler:self.skipTest('run in a Windows Visual Studio developer prompt')
        self.run_native_compiler('msvc',compiler)
