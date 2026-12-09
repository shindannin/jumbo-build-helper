"""Locate original source definitions implicated by archive and linker diagnostics."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
import time
import re

from .diagnostics import jumbo_indices, read_duplicate_log
from .link_risk import _group_scanner, file_events


def diagnostic_symbol(line):
    header = line.partition('\n')[0]
    message = re.search(r'\bLNK(?:4006|2005)\s*:\s*(.*)', header, re.I)
    if message:
        text = message[1]
    else:
        gnu = re.search(r"(?:multiple definition of\s+|duplicate symbol\s*:?\s+)[`'‘\"]?(.+)", header, re.I)
        if not gnu:
            return None
        text = re.split(r"['’`;\"]|\s+in:\s*$", gnu[1], maxsplit=1)[0].strip()
    # MSVC prints ?variable@inner@outer@@... in either locale. Avoid
    # guessing the owning scope for templates, special members or operators.
    decorated = re.search(r'\?(\w+)((?:@\w+)*)@@', text)
    if decorated and not any(ch in text[:decorated.start()] for ch in '?'):
        scopes = decorated[2].split('@')[1:]
        return '::'.join([*reversed(scopes), decorated[1]])
    if "?" in text:
        return None
    # Undecorated LLD / GNU names and MSVC's quoted, human-readable form.
    quoted = re.match(r'"([^"]+)"', text)
    if quoted:
        text = quoted[1]
    elif message:
        text = re.split(r'\s+(?:already\b|は|が)', text, maxsplit=1, flags=re.I)[0]
    name = re.search(r'(?<![\w:])([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)\s*(?:\[[^\]]*\])*$', text)
    return name[1] if name else None


def locate_sources(groups, diagnostics, include_dirs, progress, workers=1, *, group_numbers=None):
    names = {}
    object_numbers = {}
    for line in dict.fromkeys(diagnostics):
        symbol = diagnostic_symbol(line)
        indices = jumbo_indices(line)
        for number in sorted(indices):
            index = group_numbers.get(number) if group_numbers is not None else number
            if index is not None and index < len(groups):
                object_numbers[index] = number
                names.setdefault(index, set())
                if symbol:
                    names[index].add(symbol)
        if progress:
            progress.write(f'LINK DIAGNOSTIC symbol={symbol or "?"} groups={sorted(indices)} {line.strip()}')

    scan = _group_scanner(tuple(map(Path, include_dirs)))
    indices = sorted(i for i in names if names[i])
    if not indices:
        return set(names), []
    limit = min(workers, len(indices))
    if progress:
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
                                     f'jumbo_{object_numbers[index]:04} file={number}/{total} {path.name}')
        try:
            definitions, _ = scan(tuple(map(Path, groups[index])), scanning if progress else None)
            found = []
            individual = {}
            for name, sites in definitions.items():
                if name.removeprefix('extern "C" ').partition('(')[0] not in names[index]:
                    continue
                for site in sites:
                    prior = site['prior_declaration']
                    promoted = False
                    if prior and prior['source'] != site['source']:
                        # A header may already have been visited in an earlier .cpp.
                        # If the owner includes it itself, detaching it preserves external linkage.
                        owner = Path(site['source'])
                        if owner not in individual:
                            individual[owner] = scan((owner,), None)
                        alone, missing = individual[owner]
                        promoted = name not in alone and not missing
                    found.append((name, dict(site, promoted_by_group=promoted)))
            # A .props file or forced include can supply an extern declaration
            # absent from our include graph. Only match a real definition, with
            # exactly the symbol reported by the linker, in this group's .cpp files.
            absent = names[index] - {name.removeprefix('extern "C" ').partition('(')[0] for name, _ in found}
            if absent:
                for source in groups[index]:
                    for kind, scope, ident, _, line in file_events(Path(source)):
                        qualified = '::'.join((*scope, ident))
                        if kind == 'const_definition' and qualified in absent:
                            found.append((qualified, dict(path=str(source), source=str(source), line=line,
                                prior_declaration=None, promoted_by_group=False, linkage_unconfirmed=True)))
            return found
        except OSError as exc:
            if progress:
                progress.write(f'LINK SCAN skipped jumbo_{object_numbers[index]:04}: {exc}')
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
            matches.append(dict(group=index, jumbo_number=object_numbers[index], symbol=name, **site))
            if not progress:
                continue
            previous = f'{prior["path"]}:{prior["line"]}' if prior else 'unknown'
            progress.write(f'LINK SOURCE {name} jumbo_{object_numbers[index]:04} owner={site["source"]} '
                           f'definition={site["path"]}:{site["line"]} prior={previous} '
                           f'linkage={"unconfirmed" if site.get("linkage_unconfirmed") else "matched"}')
    if progress:
        progress.write(f'LINK SCAN completed={done} peak={peak}/{workers} elapsed={time.monotonic()-started:.2f}s')
    return set(names), matches


def definition_owners(matches):
    by_symbol = {}
    for match in matches:
        by_symbol.setdefault(match['symbol'], []).append(match)
    owners = set()
    for sites in by_symbol.values():
        promoted = {s['source'] for s in sites if s['promoted_by_group']}
        persistent = {s['source'] for s in sites if not s['promoted_by_group']}
        owners.update(promoted)
        if not promoted or len(persistent) > 1:
            owners.update(persistent)
    return owners


def repair_from_log(plan, path, includes, progress, workers=1):
    records = read_duplicate_log(path)
    if not records:
        raise ValueError(f'no duplicate-symbol diagnostics in {path}; use a linker log with the original diagnostic')
    indices, matches = locate_sources(plan.groups, records, includes, progress, workers,
                                      group_numbers=plan.group_numbers)
    if not indices:
        raise ValueError('no diagnosed jumbo object matches the saved partition; use its matching manifest and linker log')
    owners = definition_owners(matches)
    resolved = {(site['group'], site['symbol'].removeprefix('extern "C" ').partition('(')[0]) for site in matches}
    unresolved = set()
    for record in records:
        numbers = jumbo_indices(record)
        if numbers.intersection(plan.group_numbers) and numbers.difference(plan.group_numbers):
            raise ValueError(f'jumbo object numbers {sorted(numbers)} do not all match the saved partition; '
                             'use the manifest and log from the same build')
        symbol = diagnostic_symbol(record)
        unresolved.update(plan.group_numbers[n] for n in numbers if n in plan.group_numbers
                          and (plan.group_numbers[n], symbol) not in resolved)
    strategy = 'definition-sources'
    if unresolved:
        strategy = 'definition-sources-and-implicated-groups' if owners else 'implicated-groups'
        owners.update(str(p) for i in unresolved for p in plan.groups[i])
    if progress:
        progress.write(f'LINK IMPORT {strategy} standalone={len(owners)}')
    return dict(log=str(path), strategy=strategy, diagnostics=records,
                unresolved_jumbo_numbers=sorted(n for n, i in plan.group_numbers.items() if i in unresolved),
                source_matches=matches, standalone_sources=sorted(owners))
