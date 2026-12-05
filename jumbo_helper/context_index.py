"""Precheck individual translation units under observed incoming macro/packing states."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from pathlib import Path
import re
import subprocess
import tempfile

from .checker import PreparationError
from .diagnostics import compile_codes
from .macro_redefinition import directive_events


PACK = '#pragma pack'
LEVEL = '__INCLUDE_LEVEL__'
# Keep preparation bounded even when a popular header references many project macros.
MAX_VARIANTS = 16


def _effects(text):
    state = {}
    barrier = False
    for action, name, signature in directive_events(text, context=True):
        if action in ('clear', 'stop'):
            barrier = True
            state.clear()
            if action == 'stop':
                break
        elif action == 'pack':
            state[PACK] = signature
        elif action == 'define':
            state[name] = signature
        else:
            state[name] = None
    return barrier, state


class ContextIndex:
    def __init__(self, checker, workers=1, progress=None):
        self.effects = {}
        self.reads = {}
        self.failures = {}
        self.prepared = set()
        self.omitted = 0
        self.guards = {}
        self.unguarded = {}
        self.functions = {}
        self.used_functions = {}
        self.declared = {}
        providers = defaultdict(set)
        for path, profile in checker.profiles.items():
            filename = str(path)
            self.guards[filename] = tuple((guard, str(header)) for header, guard in profile.guard_names.items()
                                          if guard != '<pragma-once>')
            local_functions = defaultdict(set)
            declared = set()
            unguarded = set()
            for symbol in profile.symbols:
                origin = symbol.origin[0]
                if origin == filename:
                    declared.add(symbol.name)
                    if symbol.kind == 'function':
                        local_functions[symbol.scope, symbol.name].add(symbol.parameters)
                elif origin not in profile.guarded and symbol.definition and symbol.kind in ('tag', 'function'):
                    unguarded.add(origin)
            self.unguarded[filename] = unguarded
            self.declared[filename] = declared
            self.functions[filename] = local_functions
            self.used_functions[filename] = {key for key in local_functions if key[1] in profile.references}
            barrier, effects = self.effects[str(path)] = _effects(profile.texts[path])
            for name, value in effects.items():
                if value is not None:
                    providers[name, value].add(path)
        names = defaultdict(list)
        for name, value in sorted(providers):
            names[name].append(value)
        jobs = []
        self.level_sensitive = set()
        for path, profile in checker.profiles.items():
            relevant = profile.reads & names.keys()
            if PACK in names and profile.reads.intersection({'sizeof', 'alignof', 'static_assert'}):
                relevant.add(PACK)
            self.reads[str(path)] = relevant
            options = []
            if LEVEL in profile.reads and len(profile.texts) == 1:
                relevant.add(LEVEL)
                options.append((LEVEL, LEVEL+'=1'))
                self.level_sensitive.add(str(path))
            for name in sorted(relevant):
                if name == LEVEL:
                    continue
                for value in names[name]:
                    owners = providers[name, value]
                    if len(owners) == 1 and path in owners:
                        continue
                    options.append((name, value))
            singles = options[:MAX_VARIANTS]
            n = len(options)
            pairs = n*(n-1)//2 - sum(k*(k-1)//2 for k in Counter(name for name, _ in options).values())
            conditions = [(option,) for option in singles]
            if len(conditions) < MAX_VARIANTS:
                for first, second in combinations(singles, 2):
                    if first[0] != second[0]:
                        conditions.append(tuple(sorted((first, second))))
                        if len(conditions) == MAX_VARIANTS:
                            break
            self.omitted += n + pairs - len(conditions)
            jobs.extend((str(path), condition) for condition in conditions)

        with tempfile.TemporaryDirectory(prefix='jbh-context-') as tmp:
            for value in names.get(PACK, ()):
                (Path(tmp) / value).write_text(f'#pragma pack({value})\n')
            def analyze(job):
                path, condition = job
                flags = []
                for name, value in condition:
                    if name == LEVEL:
                        flags.append('-Wno-builtin-macro-redefined')
                    flags.extend(['-include', str(Path(tmp)/value)] if name == PACK else ['-D' + value])
                cmd = [*checker.analyzer, *flags, '-fno-color-diagnostics', '-fsyntax-only', path]
                try:
                    run = subprocess.run(cmd, capture_output=True, text=True, errors='replace',
                                         timeout=checker.timeout)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    raise PreparationError(f'context analysis unavailable for {path}: {exc}') from exc
                if not run.returncode:
                    return None
                # Driver failures, crashes and missing headers are not evidence of a C++ conflict.
                errors = [line for line in run.stderr.splitlines()
                          if re.search(r':\d+:\d+: error:', line)]
                if run.returncode < 0 or not errors or 'fatal error:' in run.stderr:
                    return 'unknown'
                return '/'.join(compile_codes(run.stderr, 2)) + ' ' + errors[0]
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for i, (job, result) in enumerate(zip(jobs, pool.map(analyze, jobs)), 1):
                    if result == 'unknown':
                        self.omitted += 1
                    else:
                        self.prepared.add(job)
                        if result:
                            self.failures[job] = result
                    if progress:
                        progress(f'{i}/{len(jobs)} {Path(job[0]).name}')

        # A declaration from an earlier source can rescue an isolated failure,
        # e.g. it supplies the missing name or an otherwise unavailable overload.
        self.diagnostic_names = {job: set(re.findall(r"'([A-Za-z_]\w*)'", reason))
                                 for job, reason in self.failures.items()}
        watched = set().union(*self.diagnostic_names.values())
        self.supplied = {str(path): {s.name for s in profile.symbols if s.name in watched}
                         for path, profile in checker.profiles.items()}

    def evaluate(self, ordered, *, explain_unknown=True):
        state = {}
        uncertainty = None
        supplied = set()
        guards = {}
        headers = set()
        functions = defaultdict(set)
        prior_names = set()
        for path in ordered:
            relevant = self.reads[path].intersection(state)
            if explain_unknown:
                if headers & self.unguarded[path]:
                    uncertainty = 'a header containing definitions may be expanded twice'
                for guard, header in self.guards[path]:
                    if guard in guards and guards[guard] != header:
                        uncertainty = f'different headers use include guard {guard}'
                    guards[guard] = header
                for key in self.used_functions[path]:
                    if functions.get(key, set()) - self.functions[path][key]:
                        uncertainty = f'additional overloads may affect a call to {key[1]}'
                for key, params in self.functions[path].items():
                    functions[key].update(params)
                headers.update(self.unguarded[path])
                for name in relevant & self.declared[path]:
                    if state[name].partition('=')[2] in prior_names:
                        uncertainty = f'macro {name} may rename a declaration to a visible name'
                prior_names.update(self.declared[path])
            condition = [(name, state[name]) for name in relevant]
            if path in self.level_sensitive:
                condition.append((LEVEL, LEVEL + '=1'))
            if condition:
                job = (path, tuple(sorted(condition)))
                if job in self.failures:
                    if self.diagnostic_names[job].isdisjoint(supplied):
                        settings = ', '.join(f'pack({v})' if k == PACK else v for k, v in condition)
                        return f'{settings} entering {path}: {self.failures[job]}', uncertainty
                    uncertainty = 'an earlier source declares a name mentioned in the isolated diagnostic'
                if job not in self.prepared:
                    uncertainty = 'incoming context combination was not prepared'
            supplied.update(self.supplied[path])
            barrier, effects = self.effects[path]
            if barrier:
                state.clear()
            for name, value in effects.items():
                if value is None:
                    state.pop(name, None)
                else:
                    state[name] = value
        return None, uncertainty
