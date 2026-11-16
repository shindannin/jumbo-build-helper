"""Compiler-free heuristic scoring after one-time Clang preparation.

This is a search fitness function, not a C++ validity proof. Scores retain
specific uncertainty without converting every unsupported construct to unknown.
"""
from __future__ import annotations
from collections import defaultdict
from dataclasses import dataclass
import os
from bisect import bisect_right
from pathlib import Path
import re
import time
from .checker import Checker, Symbol, _clean, _collision


@dataclass(frozen=True)
class Assessment:
    status: str
    reasons: tuple[str, ...]
    elapsed_seconds: float
    conflicts: int
    risks: int
    score: int
    method: str = 'indexed-heuristic'


@dataclass
class Index:
    symbols: dict[tuple[tuple[str, ...], str], list[Symbol]]
    visible: dict[tuple[tuple[str, ...], str], list[Symbol]]
    references: frozenset[str]
    macros: set[str]
    files: frozenset[str]
    guarded: frozenset[str]
    reads: dict[str, frozenset[str]]
    writes: dict[str, frozenset[str]]


def key(path: Path) -> str:
    # No resolve/stat/read during candidate evaluation. Preparation normalizes
    # symlinks; callers should reuse the prepared source paths.
    return os.path.abspath(os.fspath(path))


class FastChecker:
    def __init__(self, checker: Checker):
        self.checker = checker
        self.index: dict[str, Index] = {}
        self.pairs: dict[tuple[str, str], tuple[tuple[str, ...], tuple[str, ...]]] = {}
        self.pair_status = {}
        self.known_failures: dict[tuple[str, ...], str] = {}
        self.pair_evaluations = 0
        self.header_definitions = {}
        self.header_guards = {}
        self.symbol_guards = {}
        guard_spans = {}
        file_tokens = {}
        started = time.perf_counter()
        header_names = defaultdict(set)
        for path, profile in checker.profiles.items():
            for symbol in profile.symbols:
                if symbol.origin[0] != str(path) and symbol.kind in {'function', 'tag', 'variable'} and symbol.definition:
                    header_names[(symbol.scope, symbol.name)].add(symbol.origin[0])
        relevant_headers = {name for name, files in header_names.items() if len(files) > 1}
        for path, profile in checker.profiles.items():
            symbols = defaultdict(list)
            visible = defaultdict(list)
            # Main-file declarations use ordered pair comparisons. Header
            # definitions are checked separately with whole-group guard context.
            for symbol in profile.symbols:
                if symbol.origin[0] != str(path):
                    continue
                symbols[(symbol.scope, symbol.name)].append(symbol)
                visible[(tuple(s for s in symbol.scope if s != '<anonymous>'), symbol.name)].append(symbol)
            reads, writes = {}, {}
            for file, content in profile.texts.items():
                token_key = (file, profile.fingerprints[file])
                if token_key not in file_tokens:
                    clean = _clean(content)
                    file_tokens[token_key] = (
                        frozenset(re.findall(r'\b\w+\b', re.sub(r'^\s*#\s*(?:define|undef)[^\n]*', '', clean, flags=re.M))),
                        frozenset(re.findall(r'^\s*#\s*(?:define|undef)\s+(\w+)', clean, re.M)))
                reads[str(file)], writes[str(file)] = file_tokens[token_key]
            self.index[key(path)] = Index(dict(symbols), dict(visible), profile.references,
                set(writes[str(path)]), frozenset(str(f) for f in profile.texts), frozenset(profile.guarded), reads, writes)
            self.header_guards[key(path)] = frozenset(g for g in profile.guard_names.values() if g != '<pragma-once>')
            functions = []
            for symbol in profile.symbols:
                if symbol.origin[0] == str(path) or symbol.kind not in {'function', 'tag', 'variable'} or not symbol.definition:
                    continue
                if (symbol.scope, symbol.name) not in relevant_headers:
                    continue
                functions.append(symbol)
                if symbol.origin not in self.symbol_guards:
                    file = symbol.origin[0]
                    if file not in guard_spans:
                        content = profile.texts.get(Path(file), '')
                        stack, positions, states = [], [-1], [frozenset()]
                        # Preserve offsets when removing comments and strings.
                        clean = re.sub(r'/\*[\s\S]*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"',
                                       lambda m: ''.join('\n' if c == '\n' else ' ' for c in m.group()), content)
                        for match in re.finditer(r'^\s*#\s*(if|ifdef|ifndef|else|elif|endif)\b([^\n]*)', clean, re.M):
                            directive, rest = match.groups()
                            if directive in {'if', 'ifdef', 'ifndef'}:
                                negative = re.fullmatch(r'\s*!\s*defined\s*\(?\s*(\w+)\s*\)?\s*', rest) if directive == 'if' else None
                                stack.append(rest.strip() if directive == 'ifndef' else negative.group(1) if negative else None)
                            elif directive == 'endif' and stack:
                                stack.pop()
                            elif directive in {'else', 'elif'} and stack:
                                stack[-1] = None
                            positions.append(len(content[:match.end()].encode()))
                            states.append(frozenset(x for x in stack if x))
                        guard_spans[file] = (positions, states)
                    positions, states = guard_spans[file]
                    self.symbol_guards[symbol.origin] = states[bisect_right(positions, symbol.origin[1])-1]
            self.header_definitions[key(path)] = functions
        self.index_seconds = time.perf_counter() - started

    def _header_conflicts(self, ordered):
        """Compare definitions from distinct headers, respecting prior guards.

        Whole-group context matters: a third, earlier source can suppress a
        conditional definition. Do not turn these failures into pair bans.
        """
        guards, origins, definitions = set(), set(), defaultdict(list)
        for path in ordered:
            for symbol in self.header_definitions[path]:
                if symbol.origin in origins or self.symbol_guards[symbol.origin] & guards:
                    continue
                origins.add(symbol.origin)
                name = (symbol.scope, symbol.name)
                for previous in definitions[name]:
                    reason = _collision(previous, symbol)
                    if reason:
                        yield f'{previous.origin[0]} -> {symbol.origin[0]}: {symbol.name}: {reason}'
                definitions[name].append(symbol)
            guards.update(self.header_guards[path])

    def check_status(self, paths):
        """Search hot path: omit diagnostic strings and risk aggregation."""
        ordered = tuple(key(p) for p in paths)
        if not ordered or len(set(ordered)) != len(ordered) or any(p not in self.index for p in ordered):
            raise ValueError('group must contain distinct prepared sources')
        if ordered in self.known_failures or next(self._header_conflicts(ordered), None):
            return 'fail'
        for i, a in enumerate(ordered):
            for b in ordered[i+1:]:
                if self._pair_has_conflict(a, b):
                    return 'fail'
        return 'pass'

    def check_brief(self, paths, limit=128):
        """Bound counterexample diagnostics without discarding outcome/counts."""
        started = time.perf_counter()
        status = self.check_status(paths)
        ordered = tuple(key(p) for p in paths)
        header = set(self._header_conflicts(ordered))
        conflicts, risks = len(header), 0
        reasons = sorted(header)[:limit]
        for i, a in enumerate(ordered):
            for b in ordered[i+1:]:
                bad, uncertain = self._pair(a, b)
                conflicts += len(bad)
                risks += len(uncertain)
                for reason in (*bad, *uncertain)[:max(0,limit-len(reasons))]:
                    reasons.append(f'{a} -> {b}: {reason}')
        if ordered in self.known_failures:
            conflicts += 1
            if len(reasons)<limit:reasons.append('previous compiler failure: '+self.known_failures[ordered])
        return Assessment(status, tuple(reasons), time.perf_counter()-started,
                          conflicts, risks, 1000*conflicts+risks)

    def _pair_has_conflict(self, a, b):
        pair = (a, b)
        if pair in self.pair_status:
            return self.pair_status[pair]
        left, right = self.index[a], self.index[b]
        candidates = set()
        for name in left.symbols.keys() & right.symbols.keys():
            if any(_collision(x, y) for x in left.symbols[name] for y in right.symbols[name]):
                candidates.add(name[1])
        for name in left.visible.keys() & right.visible.keys():
            if name[1] in right.references and any(
                x.scope != y.scope and '<anonymous>' in x.scope + y.scope and x.kind == y.kind == 'variable'
                for x in left.visible[name] for y in right.visible[name]):
                candidates.add(name[1])
        if candidates:
            shared = left.files & right.files
            changed = set().union(*(left.writes[f] for f in left.files - shared), left.macros)
            observed = set().union(*(right.reads[f] for f in right.files - shared), right.reads[b])
            candidates.difference_update(changed & observed)
        self.pair_status[pair] = bool(candidates)
        return bool(candidates)

    def _pair(self, a: str, b: str):
        pair = (a,b)
        if pair in self.pairs:
            return self.pairs[pair]
        self.pair_evaluations += 1
        left, right = self.index[a], self.index[b]
        # Only files introduced by this source are potential new declarations.
        # A physically shared header is not an independent declaration source.
        shared = left.files & right.files
        conflicts, risks = set(), set()
        changed = set().union(*(left.writes[f] for f in left.files - shared), left.macros)
        observed = set().union(*(right.reads[f] for f in right.files - shared), right.reads[b])
        for header in shared - {a,b}:
            if header not in left.guarded | right.guarded:
                # No claim that arbitrary headers are guarded; attach a risk.
                risks.add('shared header without recognized guard: ' + header)
        overlap = changed & observed
        for macro in sorted(overlap):
            risks.add(f'macro interaction: {macro}')
        for name_key in left.symbols.keys() & right.symbols.keys():
            name = name_key[1]
            for x in left.symbols[name_key]:
                for y in right.symbols[name_key]:
                    reason = _collision(x,y)
                    if reason:
                        message = f'{"::".join((*name_key[0],name))}: {reason}'
                        if name in overlap:
                            risks.add(message + ' (macro-dependent)')
                        else:
                            conflicts.add(message)
                    elif x.kind == y.kind == 'function' and x.parameters != y.parameters and name in right.references:
                        risks.add(f'overload interaction: {name}')
        for visible in left.visible.keys() & right.visible.keys():
            for x in left.visible[visible]:
                for y in right.visible[visible]:
                    if x.origin[0] != a or y.origin[0] != b or x.scope == y.scope:
                        continue
                    if '<anonymous>' not in x.scope + y.scope:
                        continue
                    name = y.name
                    # A syntactically unqualified DeclRefExpr is a use, but this
                    # is still not full lookup/scope simulation. Restrict the conflict heuristic to non-function names.
                    if x.kind == y.kind == 'variable' and name in right.references and name not in overlap:
                        conflicts.add(f'possible ambiguous unqualified variable: {name}')
                    else:
                        risks.add(f'anonymous namespace visibility: {name}')
        result = (tuple(sorted(conflicts)), tuple(sorted(risks)))
        self.pairs[pair] = result
        return result

    def check(self, paths: list[Path]) -> Assessment:
        started = time.perf_counter()
        ordered = tuple(key(p) for p in paths)
        if not ordered or len(set(ordered)) != len(ordered):
            raise ValueError('group must contain distinct prepared sources')
        if any(p not in self.index for p in ordered):
            raise ValueError('source not prepared; recreate FastChecker after preparation')
        conflicts, risks = set(self._header_conflicts(ordered)), set()
        for i, a in enumerate(ordered):
            for b in ordered[i+1:]:
                bad, uncertain = self._pair(a,b)
                conflicts.update(f'{a} -> {b}: {r}' for r in bad)
                risks.update(f'{a} -> {b}: {r}' for r in uncertain)
        if ordered in self.known_failures:
            conflicts.add('previous compiler failure: ' + self.known_failures[ordered])
        return Assessment('fail' if conflicts else 'pass', tuple(sorted(conflicts) + sorted(risks)),
                          time.perf_counter()-started, len(conflicts), len(risks), 1000*len(conflicts)+len(risks))

    def record_failure(self, paths: list[Path], diagnostic: str) -> None:
        self.check(paths)  # validate; never generalize a group failure to pairs
        self.known_failures[tuple(key(p) for p in paths)] = diagnostic

    def group_score(self, paths: list[Path]):
        """Additive fitness state for delta moves; does not include learned group failures."""
        ordered = tuple(key(p) for p in paths)
        if len(set(ordered)) != len(ordered) or any(p not in self.index for p in ordered):
            raise ValueError('distinct prepared sources required')
        bad = risk = 0
        for i,a in enumerate(ordered):
            for b in ordered[i+1:]:
                x,y = self._pair(a,b)
                bad += len(x); risk += len(y)
        return GroupScore(ordered,bad,risk)

    def move(self, source, target, path: Path, position: int):
        """Move one file in O(source size + target size), keeping include order.

        States must originate from group_score/move on this fixed session.
        Recorded exact group failures are intentionally separate from pair score.
        """
        item = key(path)
        if item not in source.paths or set(source.paths) & set(target.paths):
            raise ValueError('source must contain item and groups must be disjoint')
        if not 0 <= position <= len(target.paths):
            raise ValueError('invalid insertion position')
        before = source.paths.index(item)
        removed = [self._pair(other,item) if i<before else self._pair(item,other)
                   for i,other in enumerate(source.paths) if other != item]
        added = [self._pair(other,item) if i<position else self._pair(item,other)
                 for i,other in enumerate(target.paths)]
        left = GroupScore(tuple(p for p in source.paths if p!=item),
                          source.conflicts-sum(len(x) for x,y in removed), source.risks-sum(len(y) for x,y in removed))
        right = GroupScore(target.paths[:position]+(item,)+target.paths[position:],
                           target.conflicts+sum(len(x) for x,y in added), target.risks+sum(len(y) for x,y in added))
        return left,right


@dataclass(frozen=True)
class GroupScore:
    paths: tuple[str, ...]
    conflicts: int
    risks: int

    @property
    def score(self):
        return 1000*self.conflicts+self.risks
