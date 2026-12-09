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
    def test_default_stops_on_unresolved_consumer_symbol(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib, app = root/'lib', root/'app'
            lib.mkdir()
            app.mkdir()
            source = lib/'a.cpp'
            source.write_text('int present(){return 1;}')
            (app/'main.cpp').write_text('int present(); int missing(); int main(){return present()+missing();}')
            config = root/'config.json'
            config.write_text(json.dumps({
                'sources': [str(source)], 'compiler': {'kind':'msvc'},
                'final_build': {'project': str(project(root, 'lib', 'StaticLibrary', ['a.cpp'])),
                                'consumer': str(project(root, 'app', 'Application', ['main.cpp']))},
            }))
            output, log, result = root/'jumbo', root/'run.log', root/'result.json'
            with patch.object(sys, 'argv', ['jbh','--config',str(config),'--checker','compiler','--optimize',
                              '--output-dir',str(output),'--result-file',str(result),'--log-file',str(log)]), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(), 2)
            data = json.loads(result.read_text(encoding='utf-8'))
            self.assertTrue(data['compile_verified'])
            self.assertFalse(data['verified'])
            self.assertEqual(data['export_skipped'], 'final_build_failed')
            self.assertFalse(output.exists())
            [attempt] = data['final_build']['attempts']
            self.assertTrue(attempt['stages'][0]['verified'])
            self.assertEqual(attempt['stages'][-1]['stage'], 'consumer')
            self.assertFalse(attempt['stages'][-1]['verified'])
            self.assertFalse(attempt['stages'][-1]['duplicates'])
            recorded = log.read_text(encoding='utf-8')
            self.assertIn('LNK2019', recorded)
            self.assertRegex(recorded, r'SKIPPED step \d+/\d+ Repairing duplicate link symbols')

    def test_fresh_split_repairs_shader_definitions_without_saved_files(self):
        import subprocess
        with tempfile.TemporaryDirectory(prefix='jbh fresh ') as tmp:
            root = Path(tmp)
            lib, app = root/'lib', root/'app'
            lib.mkdir()
            app.mkdir()
            (lib/'shader.h').write_text('#pragma once\nnamespace A { namespace B { extern const char Shader[]; } }')
            red, blue = 'red/shader.cpp', 'blue/shader.cpp'
            names = ['left.cpp', red, blue, 'right.cpp']
            for name in ('red', 'blue'):
                (lib/name).mkdir()
                (lib/name/'shader.cpp').write_text(f'#include "../shader.h"\nconst char A::B::Shader[]="{name}";\n'
                                                   f'const char* {name}_anchor(){{return A::B::Shader;}}')
            (lib/'left.cpp').write_text('int left(){return 1;}')
            (lib/'right.cpp').write_text('int right(){return 2;}')
            (lib/'Jumbo0999.cpp').write_text('int outside(){return 4;}')
            (app/'main.cpp').write_text('int left(); int right(); int outside(); const char* red_anchor(); '
                                        "int main(){return left()+right()+outside()-7 + (red_anchor()[0]!='r');}")
            consumer = project(root,'app','Application',['main.cpp'])
            proj = project(root,'lib','StaticLibrary',[*names,'Jumbo0999.cpp'])
            sources = [str(lib/name) for name in names]
            cfg = root/'config.json'
            cfg.write_text(json.dumps(dict(sources=sources,compiler={'kind':'msvc'},
                    final_build={'project':str(proj),'consumer':str(consumer)})))
            for mode in ('plain', 'integrated', 'anneal'):
                with self.subTest(mode=mode), contextlib.redirect_stderr(io.StringIO()):
                    if mode == 'integrated':
                        # The configured platform already uses two old wrappers from an imported .props.
                        for file, members in [('Jumbo0030.cpp',names[:2]), ('jumbo_0038.cpp',names[2:])]:
                            (lib/file).write_text(''.join(f'#include "{p}"\n' for p in members))
                        (lib/'jumbo_0099.cpp').write_text(f'#include "{red}"')
                        (lib/'old.props').write_text('<Project xmlns="http://schemas.microsoft.com/developer/msbuild/2003">'
                                '<ItemGroup Condition="\'$(Configuration)\'==\'Release\'"><ClCompile Include="Jumbo0030.cpp"/>'
                                '<ClCompile Include="jumbo_0038.cpp"/><ClCompile Include="jumbo_0099.cpp">'
                                '<ExcludedFromBuild>true</ExcludedFromBuild></ClCompile></ItemGroup></Project>')
                        xml = proj.read_text().replace(f'<ClCompile Include="{red}"/>','')
                        xml = xml.replace(f'<ClCompile Include="{blue}"/>', f'<ClCompile Include="{blue}">'
                                          '<ExcludedFromBuild>true</ExcludedFromBuild></ClCompile>')
                        xml = xml.replace('</Project>','<Import Project="old.props"/></Project>')
                        proj.write_text(xml)
                    if mode == 'anneal':
                        item = f'<ClCompile Include="{blue}">'
                        proj.write_text(proj.read_text().replace(item, item +
                                        '<ObjectFileName>$(IntDir)custom blue shader.obj</ObjectFileName>'))
                    before = proj.read_bytes()
                    if mode == 'plain':
                        run_dir = root/mode
                        output, log, result = run_dir/'jumbo', run_dir/'run.log', run_dir/'result.json'
                        argv = ['jbh',str(cfg),'--run-dir',str(run_dir)]
                    else:
                        output, log, result = root/mode, root/(mode+'.log'), root/(mode+'.json')
                        repair = (['--repair-link','--repair-link-risk','--iterations','8'] if mode == 'anneal'
                                  else ['--anneal','off'])
                        argv = ['jbh','--config',str(cfg),'--checker','compiler','--optimize',
                                '--initializer','split','--jobs','8',*repair,
                                '--output-dir',str(output),'--result-file',str(result),'--log-file',str(log)]
                    with patch.object(sys,'argv',argv):
                        self.assertEqual(main(), 0, log.read_text(encoding='utf-8')[-8000:])
                    data = json.loads(result.read_text(encoding='utf-8'))
                    self.assertEqual(data['initial_group_count'], 4)
                    self.assertEqual(set(data['standalone_sources']), {str(lib/red),str(lib/blue)})
                    self.assertEqual([a.get('strategy','original') for a in data['final_build']['attempts']],
                                     ['original','definition-sources'])
                    final = data['final_build']['attempts'][-1]['stages'][-1]
                    self.assertTrue(final['verified'] and final['linked_library'])
                    archive = data['final_build']['attempts'][-1]['stages'][0]
                    self.assertTrue(archive['standalone_archive_warnings'])
                    if mode == 'anneal':
                        self.assertIn('custom blue shader.obj', archive['duplicates'][0].lower())
                    self.assertIn('PHASE Repairing duplicate link symbols', log.read_text(encoding='utf-8'))
                    if mode == 'plain':
                        self.assertIn('[step 6/8] PHASE Repairing duplicate link symbols', log.read_text(encoding='utf-8'))
                        self.assertTrue(data['configuration']['final_build']['fast_repair'])
                    subprocess.run([final['target']], check=True)
                    self.assertEqual(before, proj.read_bytes())
                    if mode != 'plain':
                        manifest = json.loads((output/'manifest.json').read_text(encoding='utf-8'))
                        self.assertEqual(manifest['replaced_jumbo_groups'],
                                         {str(lib/'Jumbo0030.cpp'):sources[:2], str(lib/'jumbo_0038.cpp'):sources[2:]})

    def test_fast_repair_with_header_macro_and_irreparable_definitions(self):
        from jumbo_helper.final_build import verify_partition
        from jumbo_helper.progress import ProgressLog
        import subprocess
        for scenario in ('header', 'macro', 'consumer-collision', 'both-multi', 'original-odr'):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory(prefix="jbh edge ") as tmp:
                root = Path(tmp)
                lib, app = root/'lib', root/'app'
                lib.mkdir()
                app.mkdir()
                (lib/'values header.h').write_text('namespace ns { const int Limit=2; }')
                prior = 'namespace ns { extern const int Limit; }'
                body = '#include "values header.h"'
                if scenario == 'macro':
                    body = '#define MAKE_CONST(x) const int x=2;\nnamespace ns { MAKE_CONST(Limit) }'
                if scenario == 'original-odr':
                    body = 'namespace ns { extern const int Limit=2; }'
                texts = {'prior.cpp':prior, 'owner file.cpp':body+'\nint b(){return ns::Limit;}',
                         'other.cpp':'namespace ns { extern const int Limit=3; } int c(){return ns::Limit;}',
                         'decoy.cpp':'namespace elsewhere { const int Limit=8; }'}
                consumer = 'int b(); int c(); int main(){return b()+c()-5;}'
                if scenario == 'consumer-collision':
                    texts['other.cpp'] = 'int c(){return 3;}'
                    consumer = 'namespace ns { extern const int Limit=7; } ' + consumer
                if scenario == 'both-multi':
                    texts['extra.cpp'] = 'int extra(){return 1;}'
                for name, code in texts.items():
                    (lib/name).write_text(code)
                (app/'main.cpp').write_text(consumer)
                options = dict(project=str(project(root,'lib','StaticLibrary',texts)),
                               consumer=str(project(root,'app','Application',['main.cpp'])),
                               msbuild='MSBuild.exe', configuration='Release', platform='x64',
                               jobs=2, timeout_seconds=120, fast_repair=True)
                groups = [[str(lib/n) for n in ('prior.cpp','decoy.cpp','owner file.cpp')],
                          [str(lib/'other.cpp')]]
                if scenario == 'both-multi':
                    groups[1].append(str(lib/'extra.cpp'))
                with contextlib.redirect_stderr(io.StringIO()):
                    log = ProgressLog(root/'run.log', link_report=True)
                    try:
                        report, winner = verify_partition(groups, [], options, True, log)
                    finally:
                        log.close()
                attempts = report['attempts']
                self.assertTrue(attempts[0]['stages'][-1]['duplicates'], attempts)
                self.assertEqual(report['verified'], scenario != 'original-odr', attempts)
                self.assertLessEqual(len(attempts), 4)
                if scenario == 'original-odr':
                    self.assertIsNone(winner)
                    self.assertIsNone(report['selected_attempt'])
                    self.assertEqual(set(attempts[-1]['standalone_sources']), {str(lib/n) for n in texts})
                    continue
                if scenario == 'consumer-collision':
                    self.assertEqual(attempts[0]['stages'][-1]['stage'], 'consumer')
                if scenario in ('header', 'consumer-collision', 'both-multi'):
                    self.assertEqual(attempts[-1]['strategy'], 'definition-sources')
                    match = next(m for m in report['source_matches'] if m['prior_declaration'])
                    self.assertEqual(Path(match['path']).name, 'values header.h')
                    self.assertEqual(Path(match['source']).name, 'owner file.cpp')
                    self.assertEqual(winner[1], [str(lib/'owner file.cpp')])
                else:
                    self.assertEqual({Path(m['source']).name for m in report['source_matches']}, {'other.cpp'})
                    self.assertEqual(attempts[-1]['strategy'], 'implicated-groups')
                subprocess.run([attempts[-1]['stages'][-1]['target']], check=True)

    def test_shader_archive_members_from_saved_log_and_preconfigured_project(self):
        from jumbo_helper.diagnostics import read_duplicate_log
        from jumbo_helper.link_risk import predict
        import subprocess
        with tempfile.TemporaryDirectory(prefix='jbh shader ') as tmp:
            root = Path(tmp)
            lib, app = root/'lib', root/'app'
            lib.mkdir()
            app.mkdir()
            header = '#pragma once\n#define SHADER_BYTES 64\nnamespace A { namespace B { namespace C {\n' \
                     'using Ch = char; extern const Ch Surface[SHADER_BYTES];\n} } }'
            (lib/'shader.h').write_text(header)
            prefix = '#include "../shader.h"\n'
            red, blue = 'red/shader.cpp', 'blue/shader.cpp'
            texts = {
                red:prefix + 'namespace A { namespace B { namespace C {\n'
                          'const Ch Surface[SHADER_BYTES] = R"src({ "red"; })src"; } } }\n'
                          'const char* red_anchor(){return A::B::C::Surface;}',
                blue:prefix + 'const A::B::C::Ch A::B::C::Surface[SHADER_BYTES] = "blue";\n'
                           'const char* blue_anchor(){return A::B::C::Surface;}',
                'left.cpp':'#ifdef JBH_LIBRARY_ITEM\nint left(){return 1;}\n#else\nint left(){return 100;}\n#endif',
                'right.cpp':'int right(){return 2;}',
                'decoy.cpp':'namespace X { const char Surface[] = "A::B::C::Surface"; }',
            }
            for name, body in texts.items():
                (lib/name).parent.mkdir(exist_ok=True)
                (lib/name).write_text(body)
            src = [[str(lib/p) for p in g] for g in
                   [('left.cpp',red,'decoy.cpp'), ('right.cpp',blue)]]
            old = ['jumbo_0030.cpp','jumbo_0038.cpp']
            for name, group in zip(old, src):
                (lib/name).write_text(''.join(f'#include "{Path(p).relative_to(lib).as_posix()}"\n' for p in group))
            (lib/'excluded.cpp').write_text('#error unrelated platform input')
            proj = project(root,'lib','StaticLibrary',[*texts, *old, 'excluded.cpp'])
            xml = proj.read_text()
            for name in [*texts, 'excluded.cpp']:
                item = f'<ClCompile Include="{name}"/>'
                replacement = ('' if name in ('left.cpp',red,blue) else f'<ClCompile Include="{name}">'
                               '<ExcludedFromBuild>true</ExcludedFromBuild></ClCompile>')
                xml = xml.replace(item, replacement)
            xml = xml.replace(f'<ClCompile Include="{old[0]}"/>', f'<ClCompile Include="{old[0]}">'
                              '<PreprocessorDefinitions>JBH_LIBRARY_ITEM;%(PreprocessorDefinitions)</PreprocessorDefinitions>'
                              '</ClCompile>')
            proj.write_text(xml)
            consumer = project(root,'app','Application',['main.cpp'])
            (app/'main.cpp').write_text('int left();int right();int main(){return left()+right()-3;}')
            previous = lib/'manifest.json'
            previous.write_text(json.dumps(dict(groups=src, build_inputs=old, jumbo_files=old,
                                                verified_at_search_time=True, standalone_sources=[])))
            # Use real diagnostics and nonconsecutive object numbers from the old project.
            args = ['/nologo','/t:Rebuild','/p:Configuration=Release','/p:Platform=x64',
                    '/p:BuildProjectReferences=false','/v:minimal']
            build_log = root/'build.log'
            lib_build = subprocess.run(['msbuild',str(proj),*args],capture_output=True)
            self.assertEqual(lib_build.returncode, 0, lib_build.stdout)
            app_build = subprocess.run(['msbuild',str(consumer),*args,
                    '/flp:LogFile='+str(build_log)+';Encoding=UTF-8;Verbosity=normal'],capture_output=True)
            self.assertNotEqual(app_build.returncode, 0)
            self.assertTrue(read_duplicate_log(build_log), app_build.stdout)
            risk = predict([[Path(p) for p in g] for g in src])
            self.assertEqual([r['symbol'] for r in risk['collisions']], ['A::B::C::Surface'])
            cfg = dict(sources=[p for group in src for p in group], compiler={'kind':'msvc'},
                       final_build={'project':str(proj),'consumer':str(consumer)})
            config = root/'config.json'
            config.write_text(json.dumps(cfg))
            before = {p:p.read_bytes() for p in [proj, config, previous, *(lib/n for n in texts)]}
            log = root/'run.log'
            result = root/'result.json'
            base = ['jbh','--config',str(config),'--checker','compiler','--optimize','--anneal','off',
                    '--jobs','2','--resume',str(previous),'--log-file',str(log),'--result-file',str(result)]
            # Also resume the corrected manifest while the project still lists the old wrappers.
            for mode, extra in [('imported',['--link-log',str(build_log),'--repair-link-risk']),
                                ('live',['--repair-link']), ('resumed',[])]:
                with self.subTest(mode=mode), contextlib.redirect_stderr(io.StringIO()):
                    out = root/mode
                    command = base.copy()
                    if mode == 'resumed':
                        command[command.index('--resume')+1] = str(root/'imported'/'manifest.json')
                    with patch.object(sys,'argv',command+extra+['--output-dir',str(out)]):
                        self.assertEqual(main(), 0, log.read_text(encoding='utf-8')[-12000:])
                    data = json.loads(result.read_text(encoding='utf-8'))
                    manifest = json.loads((out/'manifest.json').read_text(encoding='utf-8'))
                    self.assertEqual(set(manifest['standalone_sources']), {str(lib/red),str(lib/blue)})
                    self.assertIn([str(lib/'left.cpp'),str(lib/'decoy.cpp')],manifest['groups'])
                    if mode == 'imported':
                        self.assertEqual(len(data['final_build']['attempts']),1)
                        matches = data['link_log_repair']['source_matches']
                        self.assertEqual({m['source'] for m in matches}, set(manifest['standalone_sources']))
                        self.assertEqual({m['symbol'] for m in matches}, {'A::B::C::Surface'})
                    if mode == 'resumed':
                        self.assertEqual(len(data['final_build']['attempts']), 1)
                        self.assertIn('LINK REPAIR unnecessary', log.read_text(encoding='utf-8'))
                        self.assertEqual(manifest['replaced_jumbo_groups'][str(lib/old[0])], src[0])
                    stages = data['final_build']['attempts'][data['final_build']['selected_attempt']]['stages']
                    self.assertEqual(stages[-1]['stage'], 'consumer')
                    self.assertTrue(stages[-1]['linked_library'])
                    subprocess.run([stages[-1]['target']],check=True)
            # With both members pulled in, the same isolation must fail closed.
            (app/'main.cpp').write_text('const char* red_anchor();const char* blue_anchor();'
                                        'int main(){return red_anchor()==blue_anchor();}')
            with contextlib.redirect_stderr(io.StringIO()), patch.object(sys,'argv',
                    base+['--link-log',str(build_log),'--output-dir',str(root/'invalid')]):
                self.assertEqual(main(),2)
            self.assertFalse((root/'invalid').exists())
            failed = json.loads(result.read_text(encoding='utf-8'))
            self.assertFalse(failed['verified'])
            self.assertTrue(any(a['stages'][-1]['stage']=='consumer' and a['stages'][-1]['duplicates']
                                for a in failed['final_build']['attempts']))
            # A missing item cannot borrow settings from a same-named wrapper in another directory.
            wrong = root/'different-checkout'/'manifest.json'
            wrong.parent.mkdir()
            wrong.write_bytes(previous.read_bytes())
            bad = base.copy()
            bad[bad.index('--resume')+1] = str(wrong)
            with contextlib.redirect_stderr(io.StringIO()), patch.object(sys,'argv',bad+['--repair-link-fast']):
                self.assertEqual(main(),2)
            self.assertIn('Missing or duplicate ClCompile item: '+str(lib/'left.cpp'),log.read_text(encoding='utf-8'))
            self.assertTrue(all(p.read_bytes() == content for p,content in before.items()))

    def test_shadow_library_same_basename_is_rejected(self):
        # The copy is byte-identical and the application runs, but the linker
        # never read the candidate path. A successful exit cannot verify it.
        from jumbo_helper.final_build import verify_partition
        from jumbo_helper.progress import ProgressLog
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib, app = root/'lib', root/'app'
            lib.mkdir()
            app.mkdir()
            (lib/'a.cpp').write_text('int a(){return 1;}')
            (app/'main.cpp').write_text('int a(); int main(){return a()-1;}')
            consumer = project(root, 'app', 'Application', ['main.cpp'])
            original = r'$(ProjectDir)..\lib\x64\Release\lib.lib'
            consumer.write_text(consumer.read_text().replace(original, '$(ProjectDir)lib.lib')
                .replace('</Project>', '<Target Name="ShadowLibrary" BeforeTargets="Link">'
                         f'<Copy SourceFiles="{original}" DestinationFiles="$(ProjectDir)lib.lib"/>'
                         '</Target></Project>'))
            options = dict(project=str(project(root,'lib','StaticLibrary',['a.cpp'])),
                           consumer=str(consumer), msbuild='MSBuild.exe', configuration='Release',
                           platform='x64',jobs=2,timeout_seconds=120,fast_repair=True)
            with contextlib.redirect_stderr(io.StringIO()):
                log = ProgressLog(root/'run.log', link_report=True)
                try:
                    report, winner = verify_partition([[str(lib/'a.cpp')]], [], options, True, log)
                finally:
                    log.close()
            stage = report['attempts'][0]['stages'][-1]
            self.assertEqual((stage['stage'],stage['returncode']), ('consumer',0))
            self.assertFalse(report['verified'])
            self.assertIsNone(winner)
            self.assertEqual(len(report['attempts']),1)
            self.assertIn('consumer link tracking', next(root.glob('run.link-*.log')).read_text(encoding='utf-8'))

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
            report = Path(json.loads(result.read_text(encoding='utf-8'))['link_report_file']).read_text(encoding='utf-8')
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
            argv=['jbh','--config',str(config),'--checker','compiler','--optimize','--compile-only','--initializer','split',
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

    def test_object_indices_ignore_lookalikes_and_aliases(self):
        from jumbo_helper.diagnostics import jumbo_indices, link_code
        line = 'my-jumbo_0003.obj : warning LNK4006: x already defined in Jumbo_1.obj'
        self.assertEqual(jumbo_indices(line+' jumbo_0004.obj.bak jumbo0001.o'), {1})
        self.assertEqual(link_code(line), 'JBH-L200')

    def test_partial_repair_uses_current_group_numbers_and_stops_on_timeout(self):
        from unittest.mock import Mock
        from jumbo_helper.final_build import verify_partition
        first = [dict(verified=False, duplicates=['jumbo_0000.obj : error LNK2005: Limit already defined'])]
        second = [dict(verified=False, duplicates=['jumbo_0002.obj : error LNK2005: Next already defined'])]
        groups = [['a','b','c'], ['d','e'], ['f','g']]
        for stage in (second, [dict(verified=False, duplicates=[], repair_blocked="MSBuild timed out")]):
            with self.subTest(stage=stage), patch('jumbo_helper.final_build.locate_sources',
                    return_value=({0}, [dict(source='b',symbol='Limit',promoted_by_group=False)])), patch('jumbo_helper.final_build.attempt',
                    side_effect=[first, stage, [dict(verified=True, duplicates=[])]]) as run:
                report, winner = verify_partition(groups, [], dict(fast_repair=True, configuration='Debug',
                                                   platform='x64'), True, Mock())
                if stage == second:
                    self.assertEqual(winner[1], ['a','b','c','d','e'])
                    self.assertEqual(report['attempts'][-1]['strategy'], 'implicated-groups')
                else:
                    self.assertEqual(run.call_count, 2)
                    self.assertIsNone(winner)

    def test_independent_origin_scans_overlap_and_keep_source_order(self):
        from threading import Barrier
        from unittest.mock import Mock
        from jumbo_helper.link_origin import locate_sources
        barrier = Barrier(2)
        def scan(paths, progress):
            barrier.wait(3)
            progress(1, 2, paths[0], paths[0])
            return {'Limit':[dict(source=str(paths[1]),path=str(paths[1]),line=1,prior_declaration=None)]}, set()
        groups = [['a','b'],['c','d']]
        log = Mock()
        with patch('jumbo_helper.link_origin._group_scanner', return_value=scan):
            _, matches = locate_sources(groups, ['jumbo_0001.obj : error LNK2005: Limit already defined in jumbo_0000.obj'],
                                        [], log, workers=2)
        self.assertEqual([m['source'] for m in matches], ['b','d'])
        self.assertTrue(any('peak=2/2' in call.args[0] for call in log.write.call_args_list))
