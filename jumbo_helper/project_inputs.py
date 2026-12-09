"""Recover installed jumbo membership for a fresh VC++ repair build."""
import locale
from pathlib import Path
import re
import subprocess
import tempfile

from .link_risk import read_source_text
from .resume import JUMBO_SOURCE_NAME


# Evaluate imports and Configuration|Platform conditions without invoking CL, LIB or LINK.
_LIST_TARGET = """<Project xmlns="http://schemas.microsoft.com/developer/msbuild/2003">
  <Target Name="JBHListActiveInputs">
    <ItemGroup>
      <_JBHActive Include="@(ClCompile)" Condition="'%(ClCompile.ExcludedFromBuild)' != 'true'" />
    </ItemGroup>
    <WriteLinesToFile File="$(MSBuildThisFileDirectory)inputs.txt" Lines="@(_JBHActive->'%(FullPath)')"
                      Encoding="UTF-8" Overwrite="true" />
  </Target>
</Project>"""
_COMMENT_OR_STRING = re.compile(r'"[^"\r\n]*"|//[^\r\n]*|/\*[\s\S]*?\*/')
_QUOTED_INCLUDE = re.compile(r'#\s*include\s*"([^"\r\n]+)"')


def wrapper_groups(inputs, sources, progress):
    # Keep the config's spelling of each path for subsequent MSBuild metadata lookups.
    configured = {p: str(p) for p in sources}
    previous = {}
    owners = {}
    for path in inputs:
        if path in configured or not JUMBO_SOURCE_NAME.fullmatch(path.name):
            continue
        if not path.is_file():
            progress.write(f'LINK INPUT retaining unavailable project item {path}')
            continue
        progress.task_detail(f'reading existing jumbo {path}')
        text = re.sub(r'\\\r?\n', '', read_source_text(path))
        text = _COMMENT_OR_STRING.sub(lambda m: m[0] if m[0].startswith('"') else ' ' + '\n'*m[0].count('\n'), text)
        members = []
        unsupported = None
        for number, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            include = _QUOTED_INCLUDE.fullmatch(line.strip())
            source = (path.parent/include[1]).resolve() if include else None
            if source in configured:
                members.append(configured[source])
            elif unsupported is None:
                unsupported = number
        if not members:
            continue
        if unsupported is not None:
            raise ValueError(f'cannot replace {path}:{unsupported}: wrapper mixes configured sources with '
                             'other code, directives or inputs; the full wrapper would be removed')
        for source in members:
            if source in owners:
                raise ValueError(f'configured source {source} occurs more than once in active jumbo inputs: '
                                 f'{owners[source]}, {path}')
            owners[source] = path
        previous[str(path)] = members
        progress.write(f'LINK INPUT existing jumbo {path} sources={len(members)}')
    return previous


def discover_project_wrappers(options, sources, progress):
    with tempfile.TemporaryDirectory(prefix='jbh-inputs-') as tmp:
        directory = Path(tmp)
        targets = directory/'inputs.targets'
        targets.write_text(_LIST_TARGET, encoding='utf-8')
        progress.task_detail(f'MSBuild project items: {options["project"]} {options["configuration"]}|{options["platform"]}')
        cmd = [options['msbuild'], options['project'], '/nologo', '/v:minimal', '/t:JBHListActiveInputs',
               '/p:Configuration='+options['configuration'], '/p:Platform='+options['platform'],
               '/p:ForceImportAfterCppTargets='+str(targets)]
        try:
            run = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=options['timeout_seconds'])
        except subprocess.TimeoutExpired as exc:
            raise ValueError(f'timed out reading MSBuild project inputs for {options["project"]}') from exc
        listing = directory/'inputs.txt'
        if run.returncode or not listing.is_file():
            diagnostic = run.stdout.decode(locale.getpreferredencoding(False), errors='replace').strip()
            raise ValueError(f'MSBuild could not list active inputs of {options["project"]} '
                             f'(exit {run.returncode}): {diagnostic}')
        inputs = [Path(p) for p in listing.read_text(encoding='utf-8-sig').splitlines() if p]
    groups = wrapper_groups(inputs, sources, progress)
    progress.write(f'LINK INPUT active={len(inputs)} existing_jumbos={len(groups)} '
                   f'configured_sources_in_jumbos={sum(map(len, groups.values()))}')
    return groups
