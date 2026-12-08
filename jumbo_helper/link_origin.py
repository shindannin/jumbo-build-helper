"""Locate source owners of duplicate symbols reported by the MSVC linker."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
import time
import re

from .diagnostics import jumbo_indices
from .link_risk import _group_scanner


def diagnostic_symbol(line):
    message = re.search(r'\bLNK(?:4006|2005)\s*:\s*(.*)', line, re.I)
    if not message:
        return None
    text = message[1]
    # MSVC prints ?variable@inner@outer@@... in either locale. Avoid
    # guessing the owning scope for templates, special members or operators.
    decorated = re.search(r'\?(\w+)((?:@\w+)*)@@', text)
    if decorated and not any(ch in text[:decorated.start()] for ch in '?'):
        scopes = decorated[2].split('@')[1:]
        return '::'.join([*reversed(scopes), decorated[1]])
    if "?" in text:
        return None
    plain = re.match(r'([A-Za-z_]\w*(?:::\w+)*)(?=\s)', text)
    return plain[1] if plain else None


def locate_sources(groups, diagnostics, include_dirs, progress, workers=1):
    names = {}
    for line in dict.fromkeys(diagnostics):
        symbol = diagnostic_symbol(line)
        indices = jumbo_indices(line)
        for index in sorted(indices):
            if index < len(groups):
                names.setdefault(index, set())
                if symbol:
                    names[index].add(symbol)
        progress.write(f'LINK DIAGNOSTIC symbol={symbol or "?"} groups={sorted(indices)} {line.strip()}')

    scan = _group_scanner(tuple(map(Path, include_dirs)))
    indices = sorted(i for i in names if names[i] and len(groups[i]) > 1)
    if not indices:
        return set(names), []
    limit = min(workers, len(indices))
    progress.phase(f'link repair scan: groups={len(indices)} workers={limit}/{workers}')
    started = time.monotonic()
    lock = Lock()
    active = peak = done = 0

    def scan_one(index):
        nonlocal active, peak, done
        with lock:
            active += 1
            peak = max(peak, active)
        def scanning(number, total, source, path):
            with lock:
                progress.task_detail(f'run={active}/{workers} groups={done}/{len(indices)} '
                                     f'jumbo_{index:04} file={number}/{total} {path.name}')
        try:
            definitions, _ = scan(tuple(map(Path, groups[index])), scanning)
            return [(name, site) for name, sites in definitions.items()
                    if name.removeprefix('extern "C" ').partition('(')[0] in names[index]
                    for site in sites]
        except OSError as exc:
            progress.write(f'LINK SCAN skipped jumbo_{index:04}: {exc}')
            return []
        finally:
            with lock:
                active -= 1
                done += 1

    if limit == 1:
        results = list(map(scan_one, indices))
    else:
        with ThreadPoolExecutor(max_workers=limit) as pool:
            results = list(pool.map(scan_one, indices))
    matches = []
    for index, sites in zip(indices, results):
        for name, site in sites:
            prior = site["prior_declaration"]
            matches.append(dict(group=index, symbol=name, **site))
            previous = f'{prior["path"]}:{prior["line"]}' if prior else 'unknown'
            progress.write(f'LINK SOURCE {name} jumbo_{index:04} owner={site["source"]} '
                           f'definition={site["path"]}:{site["line"]} prior={previous}')
    progress.write(f'LINK SCAN completed={done} peak={peak}/{workers} elapsed={time.monotonic()-started:.2f}s')
    return set(names), matches
