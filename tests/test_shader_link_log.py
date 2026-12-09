"""Recovery from a saved linker log without guessing an object's group position."""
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
from unittest.mock import Mock, patch

from jumbo_helper.diagnostics import link_code, read_duplicate_log
from jumbo_helper.final_build import standalone_archive_members, standalone_archive_warning
from jumbo_helper.link_origin import diagnostic_symbol, repair_from_log
from jumbo_helper.link_risk import CandidateLinkScreen, main
from jumbo_helper.project_inputs import wrapper_groups
from jumbo_helper.resume import read_plan


CXX = shutil.which('g++') or shutil.which('g++-13') or shutil.which('clang++')


class ShaderLogTests(unittest.TestCase):
    def test_discovery_only_replaces_complete_unambiguous_wrappers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b = root/'a.cpp', root/'b.cpp'
            a.touch()
            b.touch()
            wrapper, other = root/'jumbo_0000.cpp', root/'Jumbo0038.cpp'
            wrapper.write_text('/* old build\n#include "b.cpp" */\n # include "a.cpp" // member\n')
            other.write_text('#include "outside.cpp"\n')
            self.assertEqual(wrapper_groups([wrapper,other],[a,b],Mock()), {str(wrapper):[str(a)]})
            for extra in ('#include "outside.cpp"', '#ifdef EXTRA\n#endif', 'int registration;'):
                with self.subTest(extra=extra):
                    wrapper.write_text('#include "a.cpp"\n'+extra)
                    with self.assertRaisesRegex(ValueError,'jumbo_0000.cpp:2'):
                        wrapper_groups([wrapper],[a,b],Mock())
            wrapper.write_text('#include "a.cpp"')
            other.write_text('#include "a.cpp"')
            with self.assertRaisesRegex(ValueError,'occurs more than once'):
                wrapper_groups([wrapper,other],[a,b],Mock())
            # A configured original can itself have a jumbo-looking filename.
            self.assertEqual(wrapper_groups([wrapper],[wrapper,a],Mock()), {})

    def test_named_archive_warnings_only_between_two_direct_members(self):
        members = {'red.obj','blue shader.obj'}
        self.assertTrue(standalone_archive_warning(
            '1>red.obj : warning LNK4006: ?Shader@C@B@A@@ already defined in blue shader.obj; second definition ignored',
            members))
        self.assertTrue(standalone_archive_warning(
            ' red.obj : 警告 LNK4006: ?Shader@C@B@A@@ は既に blue shader.obj で定義されています。', members))
        for diag in ('red.obj : error LNK2005: x already defined in blue shader.obj',
                     'red.obj : warning LNK4006: x already defined in jumbo_0042.obj',
                     'red.obj : warning LNK4006: x already defined in other blue shader.obj',
                     'foreign.lib(red.obj) : warning LNK4006: x already defined in blue shader.obj',
                     'red.obj : warning LNK4006: x already defined in foreign.lib(blue shader.obj)',
                     'red.obj : warning LNK4006: x already defined in red.obj'):
            self.assertFalse(standalone_archive_warning(diag, members))

    def test_archive_members_use_the_evaluated_compile_and_library_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'compiled-objects.txt').write_text(
                'C:/lib/red/shader.cpp|obj/renamed shader.obj\n'
                'C:/lib/blue/shader.cpp|obj/\n'
                'C:/lib/direct.cpp|obj/collides.obj\n'
                'C:/lib/unused.cpp|obj/unused.obj\n'
                'C:/lib/jumbo_0001.cpp|obj/wrapper.obj\n', encoding='utf-8-sig')
            direct = [f'C:/lib/{p}' for p in ('red/shader.cpp','blue/shader.cpp','direct.cpp','unused.cpp')]
            inputs = root/'archived-inputs.txt'
            inputs.write_text('C:/LIB/obj/renamed shader.obj\nC:/lib/obj/shader.obj\n'
                              'C:/lib/obj/collides.obj\nC:/other/collides.obj\n'
                              'C:/other/unused.obj\nC:/lib/obj/wrapper.obj\n', encoding='utf-8-sig')
            self.assertEqual(standalone_archive_members(root,'C:/lib/Lib.vcxproj',direct),
                             {'renamed shader.obj','shader.obj'})

    def test_multiline_records_encodings_and_noncontiguous_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            symbol = 'A::B::C::Shader'
            ns = 'namespace A { namespace B { namespace C {'
            decl = '#pragma once\n' + ns + ' extern const char Shader[]; } } }'
            (root/'shader.h').write_text(decl)
            files = {
                'first.cpp':'#include "shader.h"\n' + ns + ' const char Shader[4]="abc"; } } }',
                'second.cpp':'#include "shader.h"\nconst char\nA::B::C::Shader[] = R"x(\nb\n)x";',
                'decoy.cpp':'#include "shader.h"\n' + ns + '\n#if 0\nconst char Shader[] = "dead";\n'
                             '#else\nextern const char Shader[];\n#endif\n'
                             'namespace { const char Shader[]="anon"; } } } } // A::B::C::Shader',
                'separate.cpp':ns + 'static const char Shader[]="static"; } } }',
                'keep.cpp':'const char* text=R"x(namespace A { const char Shader[] = "example"; })x";',
            }
            for name, text in files.items():
                (root/name).write_text(text)
            groups = [[root/'separate.cpp', root/'first.cpp'], [root/'keep.cpp'],
                      [root/'decoy.cpp',root/'second.cpp']]
            manifest = root/'manifest.json'
            manifest.write_text(json.dumps(dict(verified_at_search_time=True,groups=[list(map(str,g)) for g in groups],
                                    build_inputs=['old/Jumbo0038.cpp',str(root/'keep.cpp'),'old/jumbo_0030.cpp'],
                                    standalone_sources=[str(root/'keep.cpp')])))
            plan = read_plan(manifest, [root/name for name in files])
            self.assertEqual(plan.group_numbers, {38:0,30:2})
            build_log = root/'build.log'
            messages = [
                ('utf-16', 'lld-link: error: duplicate symbol: char const A::B::C::Shader[]\n'
                           '>>> defined at first.cpp:2\n>>>            lib.lib(Jumbo0038.cpp.obj)\n'
                           '2>  >>> defined at second.cpp:3\n2>  >>>            lib.lib(jumbo_0030.obj)\n'),
                ('cp932','lib.lib(Jumbo0038.obj) : エラー LNK2005: "char const A::B::C::Shader[]" '
                          '(?Shader@C@B@A@@3QBDB) は既に jumbo_0030.obj で定義されています。\n'
                          'LINK : fatal error LNK1169: 複数の定義\n'),
                ('utf-8',"/usr/bin/ld: lib.a(Jumbo0038.o): multiple definition of `A::B::C::Shader'; "
                          "lib.a(jumbo_0030.o): first defined here\n"),
            ]
            for encoding, message in messages:
                with self.subTest(encoding=encoding):
                    build_log.write_bytes(message.encode(encoding))
                    record, = read_duplicate_log(build_log)
                    self.assertEqual(link_code(record), 'JBH-L201')
                    self.assertEqual(diagnostic_symbol(record), symbol)
                    result = repair_from_log(plan, build_log, [], None)
                    self.assertEqual(set(result['standalone_sources']), {str(root/'first.cpp'), str(root/'second.cpp')})
                    self.assertEqual({m['jumbo_number'] for m in result['source_matches']}, {30,38})
                    self.assertEqual({Path(m['source']).name: m['line'] for m in result['source_matches']},
                                     {'first.cpp':2, 'second.cpp':3})
            build_log.write_text('jumbo_0030.obj : error LNK2005: Shader already defined in jumbo_0002.obj')
            with self.assertRaisesRegex(ValueError,'same build'):
                repair_from_log(plan, build_log, [], None)
            build_log.write_text('LINK : fatal error LNK1169: one or more multiply defined symbols found')
            with self.assertRaisesRegex(ValueError,'no duplicate-symbol'):
                repair_from_log(plan, build_log, [], None)
            build_log.write_text('jumbo_0000.obj : error LNK2005: Shader already defined in jumbo_0002.obj')
            with self.assertRaisesRegex(ValueError,'no diagnosed jumbo'):
                repair_from_log(plan, build_log, [], None)

    def test_search_screen_only_allows_duplicates_between_fixed_archive_members(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a,b,c = [root/f'{name}.cpp' for name in 'abc']
            for path in [a,b,c]:
                path.write_text('namespace A { namespace B { extern const int Limit=2; } }')
            screen = CandidateLinkScreen([], archive_standalone=[a,b])
            self.assertTrue(screen.allows(((a,),(b,))))
            self.assertFalse(screen.allows(((a,),(b,),(c,))))
            self.assertTrue(screen.allows(((a,),(b,))))
            self.assertFalse(CandidateLinkScreen([]).allows(((a,),(b,))))

    @unittest.skipUnless(sys.platform.startswith('linux') and CXX and shutil.which('ld.bfd') and shutil.which('ar'),
                         'requires a C++ compiler, GNU ld and ar')
    def test_gnu_library_repair_from_real_linker_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'shader.h').write_text('#pragma once\nnamespace A::B::C {extern const char Shader[];}')
            groups = []
            for n in (30,38):
                owner = root/f'shader{n}.cpp'
                owner.write_text(f'#include "shader.h"\nconst char A::B::C::Shader[]="{n}";')
                helper = root/f'helper{n}.cpp'
                helper.write_text(f'int helper{n}(){{return {n};}}')
                groups.append([str(owner),str(helper)])
                (root/f'jumbo_{n:04}.cpp').write_text(f'#include "{owner.name}"\n#include "{helper.name}"')
            inputs = ['jumbo_0030.cpp','jumbo_0038.cpp']
            manifest = root/'manifest.json'
            manifest.write_text(json.dumps(dict(verified_at_search_time=True,groups=groups,build_inputs=inputs)))
            (root/'main.cpp').write_text('int helper30(); int helper38(); int main(){return helper30()+helper38()-68;}')
            def link(directory, inputs):
                objs = []
                for name in inputs:
                    source = directory/name
                    obj = directory/(source.stem+'.o')
                    subprocess.run([CXX,'-std=c++17','-c',source,'-o',obj], check=True)
                    objs.append(obj)
                archive = directory/'shaders.a'
                subprocess.run(['ar','rcs',archive,*objs],check=True)
                return subprocess.run([CXX,'-fuse-ld=bfd',root/'main.cpp',archive,'-o',directory/'app'],
                                      capture_output=True, env=dict(os.environ, LC_ALL='C'))
            broken = link(root, inputs)
            self.assertNotEqual(broken.returncode, 0)
            log = root/'build.log'
            log.write_bytes(broken.stderr)
            fixed = root/'proposed'
            output = io.StringIO()
            with patch.object(sys,'argv',['link_risk',str(manifest),'--link-log',str(log),'--repair-dir',str(fixed)]), \
                    patch('subprocess.run',side_effect=AssertionError('unexpected compiler in offline analysis')), \
                    contextlib.redirect_stdout(output):
                self.assertEqual(main(),0)
            report = json.loads(output.getvalue())
            self.assertFalse(report['verified'])
            repaired = json.loads((fixed/'manifest.json').read_text())
            self.assertEqual(set(repaired['standalone_sources']), {g[0] for g in groups})
            self.assertFalse(repaired['verified_at_search_time'])
            relinked = link(fixed, repaired['build_inputs'])
            self.assertEqual(relinked.returncode, 0, relinked.stderr.decode(errors='replace'))
            subprocess.run([fixed/'app'],check=True)
