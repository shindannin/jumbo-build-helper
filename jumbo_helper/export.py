"""Export a verified partition without overwriting an existing directory."""
import json
from pathlib import Path


def export_partition(result, directory, compiler=None):
    if result.get('verified') is not True:
        raise ValueError('only compiler-verified partitions can be exported')
    return write_partition_files(result.get('best_groups', []), directory,
                                 result.get('standalone_sources', []), compiler, verified=True,
                                 replaced_jumbo_groups=result.get("replaced_jumbo_groups"))


def write_partition_files(groups, directory, standalone, compiler, *, verified, working_directory=None, replaced_jumbo_groups=None):
    if not groups or any(not group for group in groups):
        raise ValueError('partition must contain nonempty groups')
    paths=[[Path(p).resolve() for p in group] for group in groups]
    flat=[p for group in paths for p in group]
    if len(flat)!=len(set(flat)):
        raise ValueError('partition contains duplicate sources')
    for path in flat:
        if not path.is_file():raise ValueError('source does not exist: '+str(path))
        if any(c in path.as_posix() for c in ['"','\n','\r']):
            raise ValueError('source path cannot be represented by a quoted include')
    directory=Path(directory).resolve()
    direct={str(Path(p).resolve()) for p in standalone}
    if not direct.issubset(str(p) for p in flat):
        raise ValueError('standalone source missing from partition')
    if any(len(group)>1 and any(str(p) in direct for p in group) for group in paths):
        raise ValueError('standalone source in multi-source group')
    directory.mkdir(parents=True,exist_ok=False)
    inputs=[]
    files=[]
    for number,group in enumerate(paths):
        if any(str(p) in direct for p in group):
            inputs.append(str(group[0]))
            continue
        target=directory/f'jumbo_{number:04d}.cpp'
        target.write_text(''.join(f'#include "{p.as_posix()}"\n' for p in group), encoding='utf-8')
        files.append(target)
        inputs.append(target.name)
    manifest={'verified_at_search_time':verified,'source_count':len(flat),'group_count':len(paths),
              'groups':[[str(p) for p in group] for group in paths],
              'jumbo_files':[p.name for p in files], 'working_directory':working_directory or str(Path.cwd()),
              'build_inputs':inputs, 'standalone_sources':sorted(direct), 'compiler_template':compiler}
    if replaced_jumbo_groups:
        manifest['replaced_jumbo_groups'] = replaced_jumbo_groups
    (directory/'manifest.json').write_text(json.dumps(manifest,indent=2,ensure_ascii=False), encoding='utf-8')
    return files
