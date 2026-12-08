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

from jumbo_helper.__main__ import main


def project(root, name, kind, files):
    # Keep each fixture project in its own directory for independent intermediates.
    target = root / name / (name + ".vcxproj")
    target.write_text(f'''<Project DefaultTargets="Build" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">
<ItemGroup Label="ProjectConfigurations"><ProjectConfiguration Include="Release|x64"><Configuration>Release</Configuration><Platform>x64</Platform></ProjectConfiguration></ItemGroup>
<PropertyGroup Label="Globals"><WindowsTargetPlatformVersion>10.0</WindowsTargetPlatformVersion></PropertyGroup>
<Import Project="$(VCTargetsPath)\\Microsoft.Cpp.Default.props"/>
<PropertyGroup Label="Configuration"><ConfigurationType>{kind}</ConfigurationType><PlatformToolset>v143</PlatformToolset></PropertyGroup>
<Import Project="$(VCTargetsPath)\\Microsoft.Cpp.props"/>
<ItemDefinitionGroup><Link><AdditionalDependencies>$(ProjectDir)..\\lib\\x64\\Release\\lib.lib;%(AdditionalDependencies)</AdditionalDependencies></Link></ItemDefinitionGroup>
<ItemGroup>{''.join('<ClCompile Include="'+f+'"/>' for f in files)}</ItemGroup>
<Import Project="$(VCTargetsPath)\\Microsoft.Cpp.targets"/></Project>''')
    return target


@unittest.skipUnless(os.name == 'nt' and shutil.which("msbuild"), "requires MSBuild and VS C++ tools")
class FinalBuildTests(unittest.TestCase):
    def test_link_collision_repair_and_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib = root / "lib"
            lib.mkdir()
            app = root / "app"
            app.mkdir()
            texts = {"a.cpp":"extern const int Limit; int a(){return 1;}",
                     "b.cpp":"const int Limit=2; int b(){return Limit;}",
                     "c.cpp":"extern const int Limit=3; int c(){return Limit;}",
                     "pin.cpp":"int pinned(){return 0;}"}
            for f, text in texts.items():
                (lib/f).write_text(text)
            (app/"main.cpp").write_text("int a(); int b(); int c(); int pinned(); int main(){return a()+b()+c()+pinned()-6;}")
            project(root,"lib","StaticLibrary",texts)
            project(root,"app","Application",["main.cpp"])
            cfg={"sources":["lib/"+name for name in texts],"compiler":{"kind":"msvc"},
                 "standalone_sources":["lib/pin.cpp"],
                 "final_build":{"project":"lib/lib.vcxproj","consumer":"app/app.vcxproj"}}
            config=root/"config.json"
            config.write_text(json.dumps(cfg))
            # Seed the two compilable but link-incompatible jumbo groups.
            saved=root/"prior.json"
            saved.write_text(json.dumps({"verified":True,"best_groups":[[str(lib/"a.cpp"),str(lib/"b.cpp")],
                                             [str(lib/"c.cpp")],[str(lib/"pin.cpp")]]}))
            result=root/"result.json"
            argv=['jbh','--config',str(config),'--checker','compiler','--optimize','--anneal','off',
                  '--resume',str(saved),'--result-file',str(result),'--output-dir',str(root/"export"),
                  '--log-file',str(root/"run.log")]
            with contextlib.redirect_stderr(io.StringIO()):
                with patch.object(sys,'argv',argv+['--final-build']):
                    self.assertEqual(main(),2)
                self.assertFalse((root/"export").exists())
                failure=json.loads(result.read_text(encoding='utf-8'))
                self.assertFalse(failure['verified'])
                self.assertTrue(failure['final_build']['attempts'][0]['stages'][-1]['duplicates'],
                                (root/"run.log").read_text(encoding='utf-8')[-5000:])
                with patch.object(sys,'argv',argv+['--repair-link']):
                    self.assertEqual(main(),0,(root/"run.log").read_text(encoding='utf-8')[-5000:])
            final=json.loads(result.read_text(encoding='utf-8'))
            self.assertTrue(final['verified'])
            self.assertEqual(final['final_build']['attempts'][-1]['stages'][-1]['stage'],'consumer')
            manifest=json.loads((root/'export/manifest.json').read_text(encoding='utf-8'))
            self.assertIn(str(lib/'pin.cpp'),manifest['standalone_sources'])
            self.assertIn(str(lib/'b.cpp'),manifest['build_inputs'])
            selected=final['final_build']['selected_attempt']
            consumer=final['final_build']['attempts'][selected]['stages'][-1]
            self.assertTrue(Path(consumer['linked_library']).is_file())
            # A warm consumer must still relink against this attempt's library.
            obj = next(app.rglob("main.obj"))
            before = obj.stat().st_mtime_ns
            fast_argv = list(argv)
            fast_argv[fast_argv.index(str(root/"export"))] = str(root/"fast-export")
            with contextlib.redirect_stderr(io.StringIO()), patch.object(sys, 'argv', fast_argv+['--repair-link-fast']):
                self.assertEqual(main(), 0, (root/'run.log').read_text(encoding='utf-8')[-5000:])
            fast = json.loads(result.read_text(encoding='utf-8'))['final_build']
            self.assertTrue(fast['verified'])
            self.assertEqual([a['strategy'] for a in fast['attempts']], ['original', 'definition-sources'], fast)
            self.assertEqual(fast['source_matches'][0]['source'], str(lib/'b.cpp'))
            self.assertEqual(fast['source_matches'][0]['prior_declaration']['path'], str(lib/'a.cpp'))
            self.assertNotIn(str(lib/'a.cpp'), fast['attempts'][-1]['standalone_sources'])
            self.assertGreater(fast['attempts'][-1]['stages'][-1]['elapsed_seconds'], 0)
            self.assertEqual(fast['selected_attempt'], len(fast['attempts'])-1)
            linked = fast['attempts'][-1]['stages'][-1]
            self.assertEqual(linked['msbuild_target'], 'Build')
            self.assertEqual(linked['linked_library'], consumer['linked_library'])
            self.assertEqual(before, obj.stat().st_mtime_ns)
            report = next(root.glob('run.link-*.log')).read_text(encoding='utf-8')
            for label in ('LINK DIAGNOSTIC', 'LINK SOURCE', 'strategy=definition-sources', 'LINK STAGE', 'DONE '):
                self.assertIn(label, report)
            self.assertNotIn('FINAL BUILD OUTPUT', report)
            import subprocess
            subprocess.run([consumer['target']],check=True)
            self.assertTrue((root/'export/candidate.targets').is_file())

class StandaloneTests(unittest.TestCase):
    def test_all_pinned_sources_are_compiled_directly_and_exported(self):
        binary=shutil.which('clang++') or shutil.which('g++')
        if not binary:
            self.skipTest("requires C++ compiler")
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            files=['a.cpp','b.cpp']
            for f in files:
                (root/f).write_text('#if __INCLUDE_LEVEL__ != 0\n#error must compile original source\n#endif\n')
            config=root/'config.json'
            config.write_text(json.dumps({'sources':files,'standalone_sources':files,'compiler':{'kind':'clang','executable':binary}}))
            argv=['jbh','--config',str(config),'--checker','compiler','--optimize','--initializer','split',
                  '--anneal','off','--output-dir',str(root/'output'),'--result-file',str(root/'result.json'),
                  '--log-file',str(root/'run.log')]
            with contextlib.redirect_stderr(io.StringIO()),patch.object(sys,'argv',argv):
                self.assertEqual(main(),0)
            manifest=json.loads((root/'output/manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['jumbo_files'],[])
            self.assertEqual(manifest['build_inputs'],[str(root/f) for f in files])


class FinalBuildParallelOptionsTests(unittest.TestCase):
    def test_both_projects_get_requested_compiler_parallelism(self):
        from xml.etree import ElementTree
        from jumbo_helper.final_build import write_targets
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            options = {'project': 'lib.vcxproj', 'consumer': 'app.vcxproj'}
            for jobs in (1, 8):
                options['jobs'] = jobs
                document = ElementTree.parse(write_targets(root, [], set(), options))
                items = document.findall('.//{*}ItemDefinitionGroup/{*}ClCompile')
                self.assertEqual(len(items), 2)
                for item in items:
                    self.assertEqual(item.findtext('{*}MultiProcessorCompilation'), str(jobs > 1).lower())
                    self.assertEqual(item.findtext('{*}ProcessorNumber'), str(jobs))


class LinkOriginTests(unittest.TestCase):
    def test_qualified_decorated_and_plain_symbols(self):
        from jumbo_helper.link_origin import diagnostic_symbol
        self.assertEqual(diagnostic_symbol('LNK4006: ?Limit@detail@engine@@3HB already defined'),
                         'engine::detail::Limit')
        self.assertEqual(diagnostic_symbol('LNK2005: engine::Limit は既に定義されています'),
                         'engine::Limit')
        self.assertIsNone(diagnostic_symbol('LNK2005: ??$build@H@@YAXXZ already defined'))

    def test_unrecognized_symbol_falls_back_to_implicated_group(self):
        from unittest.mock import Mock
        from jumbo_helper.final_build import verify_partition
        failure = [{'verified': False, 'duplicates': ['jumbo_0000.obj : LNK2005: ??$build@H@@YAXXZ already defined']}]
        with patch('jumbo_helper.final_build.attempt', side_effect=[failure, [{'verified': True}]]) as run:
            report, winner = verify_partition([['a.cpp','b.cpp'], ['c.cpp','d.cpp']], [],
                dict(fast_repair=True, configuration='Debug', platform='x64'), True, Mock())
        self.assertEqual(run.call_count, 2)
        self.assertEqual(report['attempts'][-1]['strategy'], 'implicated-groups')
        self.assertEqual(winner, ([['a.cpp'], ['b.cpp'], ['c.cpp','d.cpp']], ['a.cpp','b.cpp']))
