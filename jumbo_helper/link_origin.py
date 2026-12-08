"""Locate source owners of duplicate symbols reported by the MSVC linker."""
from pathlib import Path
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


def locate_sources(groups, diagnostics, include_dirs, progress):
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
    matches = []
    for index, symbols in names.items():
        if not symbols or len(groups[index]) < 2:
            continue
        progress.phase(f'link repair scan: jumbo_{index:04} ({len(groups[index])} sources)')
        def scanning(number, total, source, path):
            progress.task_detail(f'jumbo_{index:04} file={number}/{total} {path.name}')
        try:
            definitions, _ = scan(tuple(map(Path, groups[index])), scanning)
        except OSError as exc:
            progress.write(f'LINK SCAN skipped jumbo_{index:04}: {exc}')
            continue
        for name, sites in definitions.items():
            base = name.removeprefix('extern "C" ').partition('(')[0]
            if base not in symbols:
                continue
            for site in sites:
                prior = site["prior_declaration"]
                matches.append(dict(group=index, symbol=name, **site))
                previous = f'{prior["path"]}:{prior["line"]}' if prior else 'unknown'
                progress.write(f'LINK SOURCE {name} jumbo_{index:04} owner={site["source"]} '
                               f'definition={site["path"]}:{site["line"]} prior={previous}')
    return set(names), matches
