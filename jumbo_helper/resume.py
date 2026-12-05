"""Validate a saved best partition before restarting the annealer."""
import json
from pathlib import Path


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
    expected={Path(p).resolve() for p in paths}
    if len(flat)!=len(set(flat)):
        raise ValueError('initial partition contains duplicate sources')
    if set(flat)!=expected:
        missing=sorted(str(p) for p in expected-set(flat))
        extra=sorted(str(p) for p in set(flat)-expected)
        raise ValueError(f'initial partition source set differs from config; missing={missing}, extra={extra}')
    return tuple(result)


def load_resume(filename, paths):
    data=json.loads(Path(filename).read_text(encoding='utf-8-sig'))
    if not isinstance(data,dict) or data.get('verified') is not True:
        raise ValueError('--resume requires a result JSON with verified=true')
    groups=data.get('best_groups')
    partition=validate_partition(groups,paths)
    if any(not Path(p).is_absolute() for group in groups for p in group):
        raise ValueError('--resume requires absolute source paths from a previous result JSON')
    return partition, data.get('standalone_sources', [])


def load_best(filename, paths):
    partition, _ = load_resume(filename, paths)
    return partition
