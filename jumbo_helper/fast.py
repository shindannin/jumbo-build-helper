"""Compiler-free heuristic scoring after one-time Clang preparation.

This is a search fitness function, not a C++ validity proof. Scores retain
specific uncertainty without converting every unsupported construct to unknown.
"""
from __future__ import annotations
from collections import defaultdict
from dataclasses import dataclass, replace
import os
from bisect import bisect_right
from pathlib import Path
import re
import time
from .macro_redefinition import MacroRedefinitions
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
    def __init__(self, checker: Checker, *, macro_errors=False, contexts=None):
        self.checker = checker
        self.contexts = contexts
        self.lookup_facts = {key(p): profile.lookup_facts for p, profile in checker.profiles.items()}
        self.index: dict[str, Index] = {}
        self.pairs: dict[tuple[str, str], tuple[tuple[str, ...], tuple[str, ...]]] = {}
        self.pair_status = {}
        self.known_failures: dict[tuple[str, ...], str] = {}
        self.pair_evaluations = 0
        self.c_functions = {key(p): tuple(s for s in profile.symbols if s.c_linkage and s.kind == 'function'
                                         and s.origin[0] == str(p)) for p, profile in checker.profiles.items()}
        self.header_definitions = {}
        self.header_guards = {}
        self.symbol_guards = {}
        self.origin_profiles = {}
        self.declarations = {}
        self.declaration_types = {}
        self.global_variables = {}
        self.global_aliases = {}
        self.member_calls = {}
        self.file_calls = {}
        self.complex_macros = {}
        self.parameter_names = {}
        self.parameter_type_uses = {}
        self.parameter_locals = {}
        self.function_declarations = {}
        self.baseline_numeric = {}
        self.typed_fields = {}
        self.function_macros = {}
        self.call_arities = {}
        self.macro_effects = {}
        self.macro_aliases = {}
        self.type_names = {}
        self.call_names = {}
        self.repeatable_origins = set()
        self.include_graph = {}
        guard_spans = {}
        file_tokens = {}
        header_numeric = {}
        file_function_macros = {}
        file_bytes, first_barrier = {}, {}
        started = time.perf_counter()
        header_names = defaultdict(set)
        header_variables = {}
        def header_kind(symbol, profile):
            if symbol.kind in {'function','tag'}: return True
            if symbol.kind != 'variable' or symbol.scope: return False
            if symbol.origin not in header_variables:
                prefix=profile.texts.get(Path(symbol.origin[0]),'').encode()[:symbol.origin[1]].decode(errors='replace')
                clean=_clean(prefix)
                header_variables[symbol.origin]=bool(re.match(r'\s*static\b',clean.rsplit('\n',1)[-1])) and clean.count('{')==clean.count('}')
            return header_variables[symbol.origin]
        for profile_number, (path, profile) in enumerate(checker.profiles.items()):
            for symbol in profile.symbols:
                if symbol.origin[0] != str(path) and symbol.definition and header_kind(symbol,profile):
                    header_names[(symbol.scope, symbol.name)].add(symbol.origin[0])
                    self.origin_profiles[symbol.origin] = self.origin_profiles.get(symbol.origin, 0) | (1 << profile_number)
        for profile_number,(path,profile) in enumerate(checker.profiles.items()):
            for symbol in profile.symbols:
                name=(symbol.scope,symbol.name)
                if symbol.origin[0]==str(path) and symbol.definition and name in header_names and header_kind(symbol,profile):
                    header_names[name].add(str(path))
                    self.origin_profiles[symbol.origin]=self.origin_profiles.get(symbol.origin,0)|(1<<profile_number)
        relevant_headers = {name for name, files in header_names.items() if len(files) > 1}
        for path, profile in checker.profiles.items():
            symbols = defaultdict(list)
            visible = defaultdict(list)
            aliases = {s.name:s.type for s in profile.symbols if s.kind=='alias' and not s.scope
                       and re.fullmatch(r'(?:unsigned|signed|short|long|int|char|float|double|bool|wchar_t|char16_t|char32_t|__int128)(?:\s+(?:int|long|char|double))*', s.type)}
            main_bytes = profile.texts[path].encode()
            # Main-file declarations use ordered pair comparisons. Header
            # definitions are checked separately with whole-group guard context.
            for symbol in profile.symbols:
                if symbol.origin[0] != str(path):
                    continue
                prefix = main_bytes[:symbol.origin[1]].decode(errors='replace').rstrip().rsplit('\n',1)[-1]
                qualified = re.search(r'((?:[A-Za-z_]\w*::)+)$',prefix)
                if qualified:
                    symbol = replace(symbol,scope=symbol.scope+tuple(qualified.group(1).split('::')[:-1]))
                if symbol.kind == 'function':
                    canonical=lambda value:re.sub(r'(?<![:\w])\w+\b',lambda m:aliases.get(m.group(),m.group()),value)
                    symbol = replace(symbol, type=canonical(symbol.type),parameters=tuple(canonical(p) for p in symbol.parameters))
                symbols[(symbol.scope, symbol.name)].append(symbol)
                visible[(tuple(s for s in symbol.scope if s != '<anonymous>'), symbol.name)].append(symbol)
            reads, writes = {}, {}
            for file, content in profile.texts.items():
                token_key = (file, profile.fingerprints[file])
                if token_key not in file_tokens:
                    clean = _clean(content)
                    file_bytes[str(file)] = content.encode()
                    barrier = re.search(r'^\s*#\s*(?:if\b|ifdef\b|ifndef\b|pragma\s+once\b)',content,re.M)
                    first_barrier[str(file)] = len(content[:barrier.start()].encode()) if barrier else len(file_bytes[str(file)])
                    file_tokens[token_key] = (
                        frozenset(re.findall(r'\b\w+\b', re.sub(r'^\s*#\s*(?:define|undef)[^\n]*', '', clean, flags=re.M))),
                        frozenset(re.findall(r'^\s*#\s*(?:define|undef)\s+(\w+)', clean, re.M)))
                    code = re.sub(r'^\s*#.*$', '', clean.replace('\\\n',''), flags=re.M)
                    blocked = {'return','throw','delete','case','else','goto','sizeof','alignof','break','continue','if','while','switch','for','co_return','co_yield'}
                    declarations=list(re.finditer(r'\b([A-Za-z_]\w*(?:::\w+)*)(?:\s+|\s*[*&]+\s*)([A-Za-z_]\w*)\s*(?=[,);=\[{}(])',code))
                    self.declarations[str(file)] = frozenset(m.group(2) for m in declarations if m.group(1) not in blocked)
                    self.declaration_types[str(file)] = frozenset(m.group(1) for m in declarations
                        if m.group(1) not in blocked and not re.search(r'\b(?:class|struct|enum)\s+$',code[max(0,m.start()-32):m.start()]))
                    self.declarations[str(file)] |= frozenset(re.findall(r'\b(?:class|typename)\s+(\w+)\s*[,>]',code))
                    self.declarations[str(file)] |= frozenset(re.findall(r'\b\w+\s*\([^;{}\n]*?\)\s*[*&]*\s+(\w+)\s*[,);=(]',code))
                    member_occurrences=list(re.finditer(r'(?:\.|->|::)\s*(\w+)\s*\(',code))
                    self.member_calls[str(file)] = frozenset(m.group(1) for m in member_occurrences)
                    self.file_calls[str(file)] = frozenset(re.findall(r'\b(\w+)\s*\(',code))
                    fields=defaultdict(set)
                    for type_name,name in re.findall(r'^\s*(\w+)\s+(\w+)\s*;',code,re.M):fields[name].add(type_name)
                    self.typed_fields[str(file)] = dict(fields)
                    parameter_groups=defaultdict(list)
                    parameter_types=defaultdict(set)
                    parameter_locals=defaultdict(set)
                    declared_calls=set();defined_calls=set()
                    braces={};stack=[]
                    for position,char in enumerate(code):
                        if char=='{':stack.append(position)
                        elif char=='}' and stack:braces[stack.pop()]=position
                    for match in re.finditer(r'\b\w+\s*\(((?:[^(){};]|\([^(){};]*\))*)\)',code):
                        names=[];types=[]
                        for parameter in match.group(1).split(','):
                            declaration=re.fullmatch(r'\s*([\w:\s<>()*&]+?)[\s*&]+(\w+)\s*(?:=.*)?',parameter)
                            if declaration:
                                names.append(declaration.group(2))
                                types.append(set(re.findall(r'\b\w+\b',declaration.group(1))))
                        call_name=re.match(r'\w+',match.group()).group()
                        if not match.group(1).strip() or len(names)==len(match.group(1).split(',')):
                            declared_calls.add(call_name)
                        if len(names)>1:
                            for name in names:parameter_groups[name].append(frozenset(names))
                            for i,name in enumerate(names):
                                for later in types[i+1:]:parameter_types[name].update(later)
                        body_start=match.end()
                        while body_start<len(code) and code[body_start].isspace():body_start+=1
                        qualifier=re.match(r'(?:const\s*)?(?:noexcept\s*)?',code[body_start:])
                        body_start+=qualifier.end()
                        if body_start in braces:defined_calls.add(match.start())
                        if names and body_start in braces:
                            body_end=braces[body_start]
                            for declaration in declarations:
                                if body_start<declaration.start()<body_end and declaration.group(1) not in blocked:
                                    prefix=code[body_start+1:declaration.start()]
                                    if prefix.count('{')==prefix.count('}'):
                                        for name in names:parameter_locals[name].add(declaration.group(2))
                    self.parameter_names[str(file)] = dict(parameter_groups)
                    self.parameter_type_uses[str(file)] = dict(parameter_types)
                    self.parameter_locals[str(file)] = dict(parameter_locals)
                    self.function_declarations[str(file)] = frozenset(declared_calls)
                    self.member_calls[str(file)] = frozenset(m.group(1) for m in member_occurrences if m.start(1) not in defined_calls)
                    calls=defaultdict(set)
                    for name,args in re.findall(r'\b(\w+)\s*\(([^(){}<>\n]*)\)',code):
                        calls[name].add(len(args.split(',')) if args.strip() else 0)
                    self.call_arities[str(file)] = dict(calls)
                    undefined=set(re.findall(r'^\s*#\s*undef\s+(\w+)',clean,re.M))
                    file_function_macros[str(file)]={name:len(args.split(',')) if args.strip() else 0
                        for name,args in re.findall(r'^\s*#\s*define\s+(\w+)\(([\w,\s]*)\)',clean,re.M) if name not in undefined}
                    header_numeric[str(file)] = frozenset(name for name,tail in re.findall(r'^\s*#\s*define\s+(\w+)([^\n]*)',clean,re.M)
                        if name not in undefined and re.match(r'\s+\(*\s*[+-]?(?:\d|\.\d)',tail))
                reads[str(file)], writes[str(file)] = file_tokens[token_key]
            effects = {}
            alias_effects = {}
            complex_effects = {}
            for directive,name,tail in re.findall(r'^\s*#\s*(define|undef)\s+([A-Za-z_]\w*)([^\n]*)',_clean(profile.texts[path]),re.M):
                effects[name] = directive=='define' and not tail.startswith('(') and bool(re.match(r'\s*\(*\s*[+-]?(?:\d|\.\d)',tail))
                alias_effects[name] = tail.strip() if directive=='define' and re.fullmatch(r'\s+[A-Za-z_]\w*\s*',tail) else None
                complex_effects[name] = directive=='define' and not tail.startswith('(') and bool(re.fullmatch(r'\s+\w+\s*\([^\n]*\)\s*',tail))
            # Numeric constants left behind by included implementation headers.
            # Ignore names explicitly undefined anywhere in that header.
            for file in profile.texts:
                if file == path: continue
                for name in header_numeric[str(file)]:
                    if name not in effects:
                        effects[name]=True
                        alias_effects[name]=None
            self.complex_macros[key(path)] = complex_effects
            function_effects={}
            for file in profile.texts:
                function_effects.update(file_function_macros[str(file)])
            for name in effects:
                function_effects[name]=file_function_macros[str(path)].get(name)
            self.function_macros[key(path)] = function_effects
            self.macro_effects[key(path)] = effects
            self.baseline_numeric[key(path)] = frozenset(name for name,value in effects.items() if value)
            self.macro_aliases[key(path)] = alias_effects
            self.type_names[key(path)] = frozenset(s.name for s in profile.symbols if s.kind=='tag' and not s.scope)
            self.call_names[key(path)] = frozenset(re.findall(r'(?<![:\w])([A-Za-z_]\w*)\s*\(',_clean(profile.texts[path])))
            self.index[key(path)] = Index(dict(symbols), dict(visible), profile.references,
                set(writes[str(path)]), frozenset(str(f) for f in profile.texts), frozenset(profile.guarded), reads, writes)
            self.global_variables[key(path)] = frozenset(s.name for group in symbols.values() for s in group if s.kind=='variable' and not s.scope)
            self.global_aliases[key(path)] = {s.name:s.type for group in symbols.values() for s in group if s.kind=='alias' and not s.scope}
            self.header_guards[key(path)] = frozenset(g for g in profile.guard_names.values() if g != '<pragma-once>')
            functions = []
            for symbol in profile.symbols:
                if not symbol.definition or not header_kind(symbol,profile):
                    continue
                if symbol.origin[0] == str(path) and (symbol.scope,symbol.name) not in relevant_headers:
                    continue
                content = profile.texts.get(Path(symbol.origin[0]), '')
                encoded = file_bytes.get(symbol.origin[0],b'')
                offset = symbol.origin[1]
                if encoded[offset:offset+len(symbol.name.encode())] != symbol.name.encode():
                    # Macro expansion/elided AST locations may not identify a
                    # physical declaration. Do not invent a second definition
                    # at an unrelated include site.
                    continue
                repeatable = symbol.origin[0] not in profile.guarded and offset < first_barrier.get(symbol.origin[0],0)
                if (symbol.scope,symbol.name) not in relevant_headers and not repeatable:
                    continue
                if repeatable:self.repeatable_origins.add(symbol.origin)
                if encoded[:offset].rstrip().endswith(b'::'):
                    # Out-of-class/namespace definitions need a qualified
                    # semantic scope, which the compact profile does not keep.
                    # Never mistake A::sentry and B::sentry for one global tag.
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
        by_name = defaultdict(list)
        for file in file_bytes:by_name[Path(file).name].append(file)
        for file,content in file_bytes.items():
            edges=[]
            for delimiter,name in re.findall(r'^\s*#\s*include\s*([<"])([^>"\n]+)[>"]',content.decode(errors='replace'),re.M):
                relative=str((Path(file).parent/name).resolve()) if delimiter=='"' else None
                candidates=[p for p in by_name[Path(name).name] if p.endswith('/'+name)]
                if relative in file_bytes:edges.append(relative)
                elif len(candidates)==1:edges.append(candidates[0])
            self.include_graph[file]=tuple(dict.fromkeys(edges))
        self.redefinitions = None
        if macro_errors:
            texts = {key(path): profile.texts[path] for path, profile in checker.profiles.items()}
            self.redefinitions = MacroRedefinitions(texts)
            for path in texts:
                self.redefinitions.events(path)
        self.index_seconds = time.perf_counter() - started

    def _expanded_files(self,path,seen):
        index=self.index[path];expanded=set();stack=[path]
        while stack:
            file=stack.pop()
            if file in expanded or (file in seen and file in index.guarded):continue
            expanded.add(file)
            stack.extend(child for child in self.include_graph.get(file,()) if child in index.files)
        return expanded

    def _group_conflicts(self, ordered):
        if self.contexts is not None:
            reason, _ = self.contexts.evaluate(ordered, explain_unknown=False)
            if reason:
                yield reason
        imports = defaultdict(set)
        linkage = {}
        templates = set()
        extern_c = defaultdict(list)
        for path in ordered:
            for symbol in self.c_functions[path]:
                for previous in extern_c[symbol.name]:
                    if symbol.scope != previous.scope:
                        reason = _collision(previous, symbol)
                        if reason:
                            yield f'{symbol.name}: {reason} across C-linkage namespaces'
                extern_c[symbol.name].append(symbol)
            facts = self.lookup_facts[path]
            for kind, name, value in facts:
                if kind == 'use' and imports.get(name, set()) - {value}:
                    yield f'JBH-C103: competing imported namespace variable {name} used in {path}'
                elif kind == 'class-template':
                    if name in templates:
                        yield f'JBH-C102: class template {name} defined again in {path}'
                    templates.add(name)
                elif kind == 'linkage':
                    previous = linkage.setdefault(name, value)
                    if previous != value:
                        yield f'JBH-C106: explicit language linkage differs for {name} in {path}'
            for kind, name, value in facts:
                if kind == 'import':
                    imports[name].add(value)
        yield from self._macro_conflicts(ordered)

    def _macro_conflicts(self, ordered):
        if self.redefinitions:
            conflict = self.redefinitions.conflict(ordered)
            if conflict:
                yield conflict
        active, aliases, seen, shadowed = {}, {}, set(), {}
        complex_active = {}
        functions = {}
        visible_types = set()
        for path in ordered:
            index = self.index[path]
            visible_types.update(self.type_names[path])
            for file in (index.files-seen)|{path}:
                for name in (functions.keys() & self.call_arities[file].keys())-index.writes[file]-index.macros:
                    expected=functions[name]
                    if any(count!=expected and not(count==0 and expected==1) for count in self.call_arities[file][name]):
                        yield f'function macro {name} expects {expected} arguments in {file}'
                available=aliases.keys()-index.writes[file]-index.macros
                for name in available & self.parameter_locals[file].keys():
                    for local in (available & self.parameter_locals[file][name])-{name}:
                        if aliases[name][0]==aliases[local][0]:
                            yield f'macros rename parameter {name} and local {local} to one identifier in {file}'
                for name in available & self.parameter_type_uses[file].keys():
                    replacement=aliases[name][0]
                    if replacement in visible_types and replacement in self.parameter_type_uses[file][name]:
                        yield f'macro {name} hides type {replacement} of a later parameter in {file}'
                for name in available & self.parameter_names[file].keys():
                    for names in self.parameter_names[file][name]:
                        renamed=[aliases[item][0] for item in names & available]
                        if len(renamed)!=len(set(renamed)):
                            yield f'macros rename distinct parameters to the same identifier in {file}'
                for name in available & self.typed_fields[file].keys():
                    type_name=aliases[name][0]
                    if file!=path and type_name in self.typed_fields[file][name] and type_name in self.declaration_types[path]:
                        yield f'macro {name} hides member type {type_name} needed in {path}'
                for name in (complex_active.keys() & (self.declarations[file] | self.member_calls[file]))-index.writes[file]-index.macros:
                    yield f'object macro {name} from {complex_active[name]} replaces a declaration name in {file}'
                for name in (aliases.keys() & self.file_calls[file])-index.writes[file]-index.macros:
                    replacement,provider=aliases[name]
                    if replacement in visible_types and (name in self.member_calls[file] or
                        (name in self.function_declarations[file] and name in self.declarations[file] and replacement in index.reads[file])):
                        yield f'macro {name} from {provider} replaces a member or function name with type {replacement} in {file}'
            for name in shadowed.keys() & self.type_names[path] & (self.declaration_types[path] | self.call_names[path]):
                yield f'global variable from {shadowed[name]} hides type {name} used in {path}'
            if active:
                for file in (index.files-seen)|{path}:
                    for name in (active.keys() & self.declarations[file])-index.writes[file]-self.baseline_numeric[path]:
                        yield f'numeric macro {name} from {active[name]} replaces a declaration name in {file}'
            for name,(replacement,provider) in aliases.items():
                target = self.global_aliases[path].get(name)
                if target is not None and name not in index.writes[path] and replacement in visible_types and target != replacement:
                    yield f'macro {name} from {provider} renames alias of {target} to existing type {replacement}'
                if name in self.declarations[path]-index.writes[path] and replacement in self.type_names[path] & self.call_names[path]:
                    yield f'macro {name} from {provider} renames a declaration to constructed type {replacement}'
            for name in self.global_variables[path]:
                effective=aliases[name][0] if name in aliases and name not in index.writes[path] else name
                shadowed[effective]=path
            for name,numeric in self.macro_effects[path].items():
                active.pop(name,None)
                if numeric:active[name]=path
                aliases.pop(name,None)
                replacement=self.macro_aliases[path][name]
                if replacement:aliases[name]=(replacement,path)
            for name,enabled in self.complex_macros[path].items():
                complex_active.pop(name,None)
                if enabled:complex_active[name]=path
            for name,arity in self.function_macros[path].items():
                functions.pop(name,None)
                if arity is not None:functions[name]=arity
            seen.update(index.files)

    def _header_conflicts(self, ordered):
        """Compare definitions from distinct headers, respecting prior guards.

        Whole-group context matters: a third, earlier source can suppress a
        conditional definition. Do not turn these failures into pair bans.
        """
        guards, origins, definitions, seen = set(), set(), defaultdict(list), set()
        for path in ordered:
            expanded=self._expanded_files(path,seen)
            for symbol in self.header_definitions[path]:
                repeated=symbol.origin in self.repeatable_origins and symbol.origin[0] in expanded
                if (symbol.origin in origins and not repeated) or self.symbol_guards[symbol.origin] & guards:
                    continue
                origins.add(symbol.origin)
                name = (symbol.scope, symbol.name)
                for previous in definitions[name]:
                    if previous.origin != symbol.origin and self.origin_profiles[previous.origin] & self.origin_profiles[symbol.origin]:
                        # Both declarations already coexist in at least one
                        # successfully analyzed original translation unit.
                        continue
                    reason = _collision(previous, symbol)
                    if reason:
                        yield f'{previous.origin[0]} -> {symbol.origin[0]}: {symbol.name}: {reason}'
                definitions[name].append(symbol)
            guards.update(self.header_guards[path])
            seen.update(self.index[path].files)

    def check_status(self, paths):
        """Search hot path: omit diagnostic strings and risk aggregation."""
        ordered = tuple(key(p) for p in paths)
        if not ordered or len(set(ordered)) != len(ordered) or any(p not in self.index for p in ordered):
            raise ValueError('group must contain distinct prepared sources')
        if ordered in self.known_failures or next(self._group_conflicts(ordered), None) or next(self._header_conflicts(ordered), None):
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
        header = set(self._header_conflicts(ordered)) | set(self._group_conflicts(ordered))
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
        conflicts, risks = set(self._header_conflicts(ordered)) | set(self._group_conflicts(ordered)), set()
        for i, a in enumerate(ordered):
            for b in ordered[i+1:]:
                bad, uncertain = self._pair(a,b)
                conflicts.update(f'{a} -> {b}: {r}' for r in bad)
                risks.update(f'{a} -> {b}: {r}' for r in uncertain)
        if ordered in self.known_failures:
            conflicts.add('previous compiler failure: ' + self.known_failures[ordered])
        status = 'fail' if conflicts else 'pass'
        if not conflicts and self.contexts is not None:
            _, uncertainty = self.contexts.evaluate(ordered)
            if uncertainty:
                risks.add(uncertainty)
                status = 'unknown'
        return Assessment(status, tuple(sorted(conflicts) + sorted(risks)),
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
