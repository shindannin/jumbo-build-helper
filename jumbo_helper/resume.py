"""Validate a saved best partition before restarting the annealer."""
from dataclasses import dataclass
import json
import re
from pathlib import Path


JUMBO_SOURCE_NAME = re.compile(r'jumbo_?(\d+)\.(?:cpp|cc|cxx)', re.I)


def validate_partition(groups, paths):
    if not isinstance(groups, (list, tuple)) or not groups:
        raise ValueError('initial partition must contain nonempty groups')
    result=[]
    for group in groups:
        if not isinstance(group, (list, tuple)) or not group:
            raise ValueError('initial partition contains an empty or invalid group')
        if not all(isinstance(p, (str, Path)) and str(p) for p in group):
            raise ValueError('initial partition contains an invalid source path')
        result.append(tuple(Path(p).resolve() for p in group))
    flat=[p for group in result for p in group]
    if len(flat)!=len(set(flat)):
        raise ValueError('initial partition contains duplicate sources')
    if paths is None:
        return tuple(result)
    expected={Path(p).resolve() for p in paths}
    if set(flat)!=expected:
        missing=sorted(str(p) for p in expected-set(flat))
        extra=sorted(str(p) for p in set(flat)-expected)
        raise ValueError(f'initial partition source set differs from config; missing={missing}, extra={extra}')
    return tuple(result)


def detach_sources(groups, direct):
    plan = []
    for group in groups:
        remaining = [p for p in group if p not in direct]
        if remaining:
            plan.append(remaining)
        plan.extend([p] for p in group if p in direct)
    return plan


@dataclass
class ResumePlan:
    groups: tuple
    standalone: set
    group_numbers: dict
    wrappers: dict


def read_plan(filename, paths=None, *, for_repair=False):
    """Read the exact object-to-input mapping before pins alter the partition."""
    filename = Path(filename)
    data = json.loads(filename.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict):
        raise ValueError('--resume expects a result JSON or a jumbo manifest')
    manifest = 'groups' in data and 'best_groups' not in data
    if manifest:
        if data.get('verified_at_search_time') is not True and not for_repair:
            raise ValueError('--resume requires a verified manifest, or a real repair build')
        groups = data['groups']
    elif data.get('verified') is True:
        groups = data.get('best_groups')
    elif for_repair and data.get('compile_verified') is True and data.get('stop_reason') == 'final_build_failed':
        groups = data.get('search_best_groups')
    else:
        raise ValueError('--resume requires a result JSON with verified=true')
    partition = validate_partition(groups, paths)
    if any(not Path(p).is_absolute() for group in groups for p in group):
        raise ValueError('--resume requires absolute source paths from the previous build')
    raw = data.get('standalone_sources', [])
    if not isinstance(raw, list) or not all(isinstance(p, str) and Path(p).is_absolute() for p in raw):
        raise ValueError('invalid standalone_sources in resume data')
    direct = {Path(p).resolve() for p in raw}
    originals = {p for group in partition for p in group}
    if not direct <= originals:
        raise ValueError('unknown standalone source in resume data')

    numbers = {}
    wrappers = {}
    inputs = data.get('build_inputs') if manifest else None
    wrapped = [i for i, group in enumerate(partition) if not (len(group) == 1 and group[0] in direct)]
    if manifest:
        if not isinstance(inputs, list) or len(inputs) != len(partition) or not all(isinstance(x, str) for x in inputs):
            raise ValueError('manifest.build_inputs must correspond to groups in order')
        for i, group in enumerate(partition):
            if direct.intersection(group) and (len(group) != 1 or (filename.parent / inputs[i]).resolve() != group[0]):
                raise ValueError('manifest standalone input does not match its source group')
        names = [inputs[i] for i in wrapped]
    else:
        names = data.get('jumbo_files', [])
    if not isinstance(names, list) or (names and len(names) != len(wrapped)):
        raise ValueError('resume jumbo file list does not match group membership')
    if names:
        for i, name in zip(wrapped, names):
            if not isinstance(name, str):
                raise ValueError('invalid wrapper path in resume data')
            path = (filename.parent / name).resolve()
            match = JUMBO_SOURCE_NAME.fullmatch(path.name)
            if not match or path in originals or int(match[1]) in numbers:
                raise ValueError(f'ambiguous jumbo input in resume data: {name}')
            numbers[int(match[1])] = i
            wrappers[str(path)] = list(map(str, partition[i]))
    else:
        # Results saved without --output-dir still use the generated group numbers.
        numbers = {i: i for i in wrapped}
    previous = data.get('replaced_jumbo_groups', {})
    if not isinstance(previous, dict):
        raise ValueError('invalid replaced_jumbo_groups in resume data')
    for name, members in previous.items():
        path = Path(name)
        if not path.is_absolute() or not JUMBO_SOURCE_NAME.fullmatch(path.name) or path.resolve() in originals:
            raise ValueError(f'invalid previous jumbo path: {name}')
        if not isinstance(members, list) or not members or not all(isinstance(p, str) and
                Path(p).is_absolute() and Path(p).resolve() in originals for p in members):
            raise ValueError(f'invalid previous jumbo membership: {name}')
        wrappers.setdefault(str(path.resolve()), list(dict.fromkeys(str(Path(p).resolve()) for p in members)))
    return ResumePlan(partition, direct, numbers, wrappers)


def load_resume(filename, paths):
    plan = read_plan(filename, paths)
    return plan.groups, sorted(map(str, plan.standalone))


def load_best(filename, paths):
    return read_plan(filename, paths).groups
