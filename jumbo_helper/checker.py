from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from .dependencies import parse_dependencies
import subprocess
import tempfile
import time
from dataclasses import dataclass, replace


class PreparationError(RuntimeError):
    """Analyzer failure; this is not a negative compatibility prediction."""


@dataclass(frozen=True)
class Prediction:
    status: str  # pass / fail / unknown (all are predictions, not compiler proofs)
    reasons: tuple[str, ...]
    elapsed_seconds: float


@dataclass(frozen=True)
class Symbol:
    scope: tuple[str, ...]
    name: str
    kind: str
    type: str
    parameters: tuple[str, ...]
    definition: bool
    defaults: tuple[int, ...]
    storage: str
    constexpr: bool
    c_linkage: bool
    origin: tuple[str, int]


@dataclass
class Profile:
    path: Path
    symbols: list[Symbol]
    texts: dict[Path, str]
    guarded: set[str]
    guard_names: dict[Path, str]
    writes: set[str]
    reads: set[str]
    risks: set[str]
    fingerprints: dict[Path, str]
    elapsed_seconds: float
    references: frozenset[str] = frozenset()
    lookup_facts: tuple = ()


def _clean(text: str) -> str:
    # Keep line breaks so anchored preprocessor directives remain meaningful.
    pattern = r'R"([^ ()\\\t\n]{0,16})\([\s\S]*?\)\1"|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*[\s\S]*?\*/'
    return re.sub(pattern, lambda m: "\n" * m.group().count("\n") or " ", text)


def _guard(text: str) -> str | None:
    clean = _clean(text).strip()
    if re.match(r'#\s*pragma\s+once\b', clean):
        return "<pragma-once>"
    match = re.match(r'#\s*(?:ifndef\s+(\w+)|if\s+!\s*defined\s*\(?\s*(\w+)\s*\)?)\s*\n\s*#\s*define\s+(\w+)\b', clean)
    if not match or (match.group(1) or match.group(2)) != match.group(3):
        return None
    depth = 0
    lines = clean.splitlines()
    for i, line in enumerate(lines):
        directive = re.match(r'\s*#\s*(if|ifdef|ifndef|endif|else|elif)\b', line)
        if not directive:
            continue
        kind = directive.group(1)
        if kind in {"if", "ifdef", "ifndef"}:
            depth += 1
        elif kind in {"else", "elif"} and depth == 1:
            return None
        elif kind == "endif":
            depth -= 1
            if depth == 0:
                return match.group(3) if not "\n".join(lines[i + 1:]).strip() else None
    return None


def _type(node: dict) -> str:
    t = node.get("type", {})
    return t.get("desugaredQualType", t.get("qualType", ""))


def _extract(ast: dict, source: Path) -> tuple[list[Symbol], set[str]]:
    symbols: list[Symbol] = []
    risks: set[str] = set()
    last_file = str(source)
    alias_names: set[str] = set()

    # Clang elides repeated filenames in JSON locations. Resolve them in AST order,
    # including bodies we do not subsequently treat as namespace declarations.
    def locations(node: dict) -> None:
        nonlocal last_file
        if node.get("kind") in {"TypeAliasDecl", "TypedefDecl"} and node.get("name"):
            alias_names.add(node["name"])
        loc = node.get("loc", {})
        if "spellingLoc" in loc or "expansionLoc" in loc:
            risks.add("macro-expanded declaration")
            loc = loc.get("expansionLoc", loc.get("spellingLoc", {}))
        last_file = loc.get("file", last_file)
        node["_origin"] = (last_file, loc.get("offset", -1))
        for child in node.get("inner", []):
            locations(child)
    locations(ast)

    def inspect_expression(node: dict) -> None:
        kind = node.get("kind", "")
        if kind in {"CallExpr", "CXXMemberCallExpr", "CXXOperatorCallExpr", "UnresolvedLookupExpr", "CXXDependentScopeMemberExpr"}:
            risks.add("name lookup in expressions may change after merging")
        for child in node.get("inner", []):
            inspect_expression(child)

    def visit(node: dict, scope: tuple[str, ...], c_linkage: bool = False) -> None:
        kind = node.get("kind", "")
        if node.get("isImplicit"):
            return
        if kind == "TranslationUnitDecl":
            for child in node.get("inner", []):
                visit(child, scope, c_linkage)
            return
        if kind == "NamespaceDecl":
            if node.get("name"):
                symbols.append(Symbol(scope, node["name"], "namespace", "", (), False, (), "", False, False, tuple(node["_origin"])))
            if node.get("isInline"):
                risks.add("inline namespace lookup")
            for child in node.get("inner", []):
                visit(child, scope + (node.get("name", "<anonymous>"),), c_linkage)
            return
        if kind == "LinkageSpecDecl":
            if node.get("language") == "C++":
                risks.add("explicit C++ language linkage")
            for child in node.get("inner", []):
                visit(child, scope, node.get("language") == "C")
            return
        name = node.get("name", "")
        origin = tuple(node["_origin"])
        if not name or origin[1] < 0:
            if kind not in {"EmptyDecl", "BuiltinType", "TypedefDecl"}:
                risks.add(f"unsupported declaration: {kind}")
            return
        children = node.get("inner", [])
        params: tuple[str, ...] = ()
        defaults: tuple[int, ...] = ()
        definition = False
        symbol_kind = ""
        if kind == "FunctionDecl":
            symbol_kind = "function"
            parameter_nodes = [c for c in children if c["kind"] == "ParmVarDecl"]
            params = tuple(_parameter_type(_type(c)) for c in parameter_nodes)
            if node.get("variadic"):
                params += ("...",)
            defaults = tuple(i for i, c in enumerate(parameter_nodes) if "init" in c)
            result_type = _type(node).split(" (", 1)[0]
            if set(re.findall(r"\b[A-Za-z_]\w*\b", result_type)) & alias_names:
                risks.add("return type alias needs canonical type resolution")
            definition = any(c["kind"] in {"CompoundStmt", "CXXTryStmt"} for c in children) or node.get("explicitlyDeleted", False)
            inspect_expression(node)
        elif kind == "VarDecl":
            symbol_kind = "variable"
            definition = node.get("storageClass") != "extern" or "init" in node
            inspect_expression(node)
        elif kind in {"CXXRecordDecl", "RecordDecl", "EnumDecl"}:
            symbol_kind = "tag"
            definition = node.get("completeDefinition", False) or (kind == "EnumDecl" and any(c["kind"] == "EnumConstantDecl" for c in children))
            if kind == "EnumDecl":
                if not node.get("scopedEnumTag"):
                    for child in children:
                        if child["kind"] == "EnumConstantDecl":
                            symbols.append(Symbol(scope, child["name"], "enumerator", _type(child), (), True, (), "", False, c_linkage, tuple(child["_origin"])))
            else:
                # Class-local members are not global conflicts. Their lookup can
                # nevertheless change when a preceding source introduces names.
                inspect_expression(node)
        elif kind in {"TypeAliasDecl", "TypedefDecl"}:
            symbol_kind = "alias"
        elif kind == "StaticAssertDecl":
            risks.add("static assertion can depend on the merged context")
            return
        else:
            risks.add(f"unsupported declaration: {kind}")
            return
        symbol_type = _type(node)
        if symbol_kind == "tag":
            symbol_type = ("enum:" + str(node.get("scopedEnumTag", "")) + ":" + str(node.get("fixedUnderlyingType", {}).get("qualType", ""))) if kind == "EnumDecl" else ("union" if node.get("tagUsed") == "union" else "record")
        symbols.append(Symbol(scope, name, symbol_kind, symbol_type, params, bool(definition), defaults,
                              node.get("storageClass", ""), bool(node.get("constexpr")), c_linkage, origin))
    visit(ast, ())
    return symbols, risks


def _lookup_facts(ast, path, text):
    """Summarize global using-directives, unqualified variable uses and explicit linkage."""
    namespaces = {}
    variables = {}
    imports = []
    facts = set()

    def declarations(node, scope=(), language=None):
        kind = node.get('kind')
        if kind == 'NamespaceDecl':
            scope += (node.get('name', '<anonymous>'),)
            namespaces[node['id']] = scope
        elif kind == 'LinkageSpecDecl':
            language = node.get('language')
        elif kind == 'VarDecl':
            if scope and node.get('name'):
                variables[node['id']] = (scope, node['name'])
            return
        elif kind == 'UsingDirectiveDecl' and not scope:
            if node.get('_origin', (None,))[0] == str(path):
                imports.append(node.get('nominatedNamespace', {}).get('id'))
            return
        elif kind == 'ClassTemplateDecl':
            if (node.get('_origin', (None,))[0] == str(path)
                    and any(c.get('completeDefinition') for c in node.get('inner', ()))):
                facts.add(('class-template', '::'.join((*scope, node['name'])), ''))
            return
        elif kind == 'FunctionDecl':
            if language and node.get('_origin', (None,))[0] == str(path):
                params = [_parameter_type(_type(p)) for p in node.get('inner', ()) if p['kind'] == 'ParmVarDecl']
                if node.get('variadic'):
                    params.append('...')
                name = '::'.join((*scope, node['name'])) + '(' + ','.join(params) + ')'
                facts.add(('linkage', name, language))
            return
        elif kind != 'TranslationUnitDecl':
            return
        for child in node.get('inner', ()):
            declarations(child, scope, language)

    declarations(ast)
    imported = {namespaces[i] for i in imports if i in namespaces}
    for scope, name in variables.values():
        if scope in imported:
            facts.add(('import', name, '::'.join(scope)))

    def uses(node):
        if node.get('kind') == 'DeclRefExpr' and node.get('_origin', (None,))[0] == str(path):
            target = variables.get(node.get('referencedDecl', {}).get('id'))
            if target and target[0] in imported:
                begin = node.get('range', {}).get('begin', {})
                end = node.get('range', {}).get('end', {})
                if 'offset' in begin and 'offset' in end:
                    spelling = text[begin['offset']:end['offset'] + end.get('tokLen', 0)]
                    if spelling == target[1].encode():
                        facts.add(('use', target[1], '::'.join(target[0])))
        for child in node.get('inner', ()):
            uses(child)

    # Restrict lookup to global functions, where a preceding global using-directive
    # can participate. Local using-declarations may hide its candidates.
    if imported and not re.search(rb'\busing\s+(?:::)?\w+\s*::', text):
        for child in ast.get('inner', ()):
            if child.get('kind') == 'FunctionDecl' and child.get('_origin', (None,))[0] == str(path):
                uses(child)
    return tuple(sorted(facts))


def prepare(path: Path, analyzer: list[str], timeout: float) -> Profile:
    started = time.perf_counter()
    path = path.resolve()
    with tempfile.TemporaryDirectory(prefix="jbh-analyze-") as tmp:
        dep = Path(tmp) / "deps.d"
        command = [*analyzer, "-fsyntax-only", "-Xclang", "-ast-dump=json", "-MD", "-MF", str(dep), "-MT", "jbh", str(path)]
        try:
            result = subprocess.run(command, capture_output=True, text=True, errors='replace', timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PreparationError(f"{path}: analyzer {analyzer[0]} unavailable or timed out: {exc}") from exc
        if result.returncode:
            raise PreparationError(f"{path}: standalone analysis failed:\n{result.stderr}")
        try:
            ast = json.loads(result.stdout)
            dependencies = parse_dependencies(dep.read_text(encoding='utf-8'))
        except (ValueError, OSError) as exc:
            raise PreparationError(f"{path}: invalid Clang AST or dependency output: {exc}") from exc
    symbols, risks = _extract(ast, path)
    origins = {name: str(Path(name).resolve()) for name in {s.origin[0] for s in symbols}}
    symbols = [replace(s, origin=(origins[s.origin[0]], s.origin[1])) for s in symbols]
    texts = {p: p.read_text(encoding="utf-8", errors="replace") for p in {path, *(Path(x).resolve() for x in dependencies)}}
    guard_names = {p: g for p, text in texts.items() if p != path and (g := _guard(text))}
    guarded = {str(p) for p in guard_names}
    writes: set[str] = set()
    reads: set[str] = set()
    fingerprints = {}
    for p, text in texts.items():
        fingerprints[p] = hashlib.sha256(text.encode()).hexdigest()
        clean = _clean(text)
        guard = _guard(text) if p != path else None
        defines = set(re.findall(r'^\s*#\s*(?:define|undef)\s+(\w+)', clean, re.M))
        # Header guards are ordinary macro state, but their normal deduplication
        # is handled via physical header identity below.
        writes.update(defines - {guard})
        without_defines = re.sub(r'^\s*#\s*(?:define|undef)[^\n]*', '', clean, flags=re.M)
        reads.update(re.findall(r'\b[A-Za-z_]\w*\b', without_defines))
        if re.search(r'\b__(?:COUNTER|INCLUDE_LEVEL|BASE_FILE)__\b', clean):
            risks.add("context-dependent predefined macro")
        if re.search(r'^\s*#\s*pragma\s+(?!once\b)', clean, re.M):
            risks.add("pragma state may cross source boundaries")
        if re.search(r'^\s*#\s*include\s+[^<"\s]', text, re.M):
            risks.add("macro-based include")
    references: set[str] = set()
    # Clang locations are byte offsets into the original file (including CRLF).
    main_text = path.read_bytes()
    def collect_references(node):
        if node.get("kind") == "DeclRefExpr" and node.get("_origin", (None,))[0] == str(path):
            name = node.get("referencedDecl", {}).get("name", "")
            bounds = node.get("range", {})
            begin, end = bounds.get("begin", {}), bounds.get("end", {})
            if name and "offset" in begin and "offset" in end:
                spelling = main_text[begin["offset"]:end["offset"] + end.get("tokLen", 0)]
                if spelling == name.encode("utf-8"):
                    references.add(name)
        for child in node.get("inner", []):
            collect_references(child)
    collect_references(ast)
    return Profile(path, symbols, texts, guarded, guard_names, writes, reads, risks, fingerprints, time.perf_counter() - started, frozenset(references),
                   _lookup_facts(ast, path, main_text))


def _parameter_type(t: str) -> str:
    # Ignore top-level cv on by-value parameters, retain pointee/reference cv.
    if "*" not in t and "&" not in t:
        return re.sub(r"\b(?:const|volatile)\s*", "", t).strip()
    if "&" not in t:
        return re.sub(r"(?<=\*)\s*(?:(?:const|volatile)\s*)+$", "", t).strip()
    return t


def _function_type(t: str) -> str:
    # Parameter equivalence is checked separately; preserve result and noexcept.
    return t.split(" (", 1)[0] + (" noexcept" if t.endswith("noexcept") else "")


def _collision(a: Symbol, b: Symbol) -> str | None:
    if a.kind == b.kind == "function":
        if a.parameters != b.parameters:
            return "C-linkage functions cannot overload" if a.c_linkage or b.c_linkage else None
        if _function_type(a.type) != _function_type(b.type):
            return "incompatible function declarations"
        if a.definition and b.definition:
            return "function redefinition"
        if set(a.defaults) & set(b.defaults):
            return "repeated default argument"
        if a.constexpr != b.constexpr:
            return "inconsistent constexpr declaration"
        if (a.storage == "static") != (b.storage == "static") and b.storage == "static":
            return "external declaration followed by static declaration"
        return None
    if a.kind == b.kind == "variable":
        if a.type != b.type:
            return "incompatible variable declarations"
        if a.definition and b.definition:
            return "variable redefinition"
        if a.storage != "static" and b.storage == "static":
            return "external declaration followed by static declaration"
        return None
    if a.kind == b.kind == "tag":
        if a.type != b.type:
            return "incompatible tag declarations"
        if a.definition and b.definition:
            return "type redefinition"
        return None
    if a.kind == b.kind == "alias":
        return "incompatible type aliases" if a.type != b.type else None
    if a.kind == b.kind == "namespace":
        return None
    if "namespace" in {a.kind, b.kind}:
        return "namespace and another declaration use the same name"
    if "tag" in {a.kind, b.kind}:
        # C++ permits a type name and a non-type name to coexist. Aliases have
        # additional rules and are left to the unknown path in check().
        return None
    return "different declaration kinds use the same name"


class Checker:
    """Immutable-source session. Preparation runs Clang; check() never does.

    Recreate the session if sources, dependencies, or compiler settings change.
    C++ semantic completeness is deliberately not claimed.
    """
    def __init__(self, analyzer: list[str] | None = None, timeout: float = 60):
        self.analyzer = list(analyzer or ["clang++", "-std=c++17"])
        self.timeout = timeout
        self.profiles: dict[Path, Profile] = {}
        self._cache: dict[tuple[Path, ...], Prediction] = {}

    def prepare(self, paths: list[Path], workers: int = 1, on_prepared=None, on_error=None) -> None:
        if workers < 1:
            raise ValueError("workers must be positive")
        pending = list(dict.fromkeys(p.resolve() for p in paths if p.resolve() not in self.profiles))
        shared_texts, shared_symbols = {}, {}
        def compact(profile):
            profile.texts = {p: shared_texts.setdefault((p, profile.fingerprints[p]), text)
                             for p, text in profile.texts.items()}
            profile.symbols = [shared_symbols.setdefault(s, s) for s in profile.symbols]
        for profile in self.profiles.values():
            compact(profile)
        def accept(profile):
            compact(profile)
            self.profiles[profile.path] = profile
            if on_prepared:
                on_prepared(profile)
        if workers == 1:
            for path in pending:
                try:profile=prepare(path, self.analyzer, self.timeout)
                except Exception as exc:
                    if on_error:on_error(path,exc)
                    raise
                accept(profile)
        elif pending:
            # Parsing JSON/AST in separate processes avoids the Python GIL.
            # Only the parent publishes profiles and calls progress callbacks.
            from concurrent.futures import ProcessPoolExecutor, as_completed
            with ProcessPoolExecutor(max_workers=workers) as pool:
                jobs = {pool.submit(prepare, path, self.analyzer, self.timeout):path for path in pending}
                for job in as_completed(jobs):
                    try:profile=job.result()
                    except Exception as exc:
                        if on_error:on_error(jobs[job],exc)
                        raise
                    accept(profile)

    def check(self, paths: list[Path]) -> Prediction:
        started = time.perf_counter()
        key = tuple(p.resolve() for p in paths)
        if not key:
            raise ValueError("a jumbo group must contain at least one source")
        if key in self._cache:
            p = self._cache[key]
            return Prediction(p.status, p.reasons, time.perf_counter() - started)
        missing = [str(p) for p in key if p not in self.profiles]
        if missing:
            raise ValueError(f"prepare sources before checking: {missing}")
        # A single include can itself alter context-sensitive builtins.
        unknown: set[str] = set()
        seen: dict[tuple[tuple[str, ...], str], list[tuple[int, Symbol]]] = {}
        guards: dict[str, Path] = {}
        c_names: dict[str, list[tuple[int, Symbol]]] = {}
        visible_names: dict[tuple[tuple[str, ...], str], list[tuple[int, tuple[str, ...]]]] = {}
        seen_header_symbols: set[tuple[str, int]] = set()
        macros: set[str] = set()
        content: dict[Path, str] = {}
        failures: list[str] = []
        for owner, path in enumerate(key):
            profile = self.profiles[path]
            unknown.update(profile.risks)
            for header, guard in profile.guard_names.items():
                if guard and guard != "<pragma-once>":
                    if guard in guards and guards[guard] != header:
                        unknown.add(f"different headers share include guard: {guard}")
                    guards[guard] = header
            overlap = macros & profile.reads
            if overlap:
                unknown.add("macro influence from previous source: " + ", ".join(sorted(overlap)))
            macros.update(profile.writes)
            for file, digest in profile.fingerprints.items():
                if file in content and content[file] != digest:
                    unknown.add(f"dependency changed during preparation: {file}")
                content[file] = digest
            for symbol in profile.symbols:
                if symbol.origin[0] in profile.guarded:
                    if symbol.origin in seen_header_symbols:
                        continue
                    # Mark only after the entire profile so redeclarations in
                    # this source remain available for cross-source checking.
                name_key = (symbol.scope, symbol.name)
                comparisons = list(seen.get(name_key, []))
                if symbol.c_linkage and symbol.kind in {"function", "variable"}:
                    comparisons += [(i, p) for i, p in c_names.get(symbol.name, []) if p.scope != symbol.scope]
                    c_names.setdefault(symbol.name, []).append((owner, symbol))
                # Names in unnamed namespaces are made visible in the enclosing
                # namespace by an implicit using-directive. Full lookup is not
                # captured by independently parsed declaration lists.
                visible_key = (tuple(x for x in symbol.scope if x != "<anonymous>"), symbol.name)
                if any(i != owner and other_scope != symbol.scope for i, other_scope in visible_names.get(visible_key, [])):
                    unknown.add("anonymous namespace and enclosing name lookup")
                visible_names.setdefault(visible_key, []).append((owner, symbol.scope))
                for previous_owner, previous in comparisons:
                    if previous_owner == owner:
                        continue
                    if "tag" in {previous.kind, symbol.kind} and previous.kind != symbol.kind and "namespace" not in {previous.kind, symbol.kind}:
                        unknown.add("tag and ordinary name interaction")
                    reason = _collision(previous, symbol)
                    if reason:
                        failures.append(f"{'::'.join((*symbol.scope, symbol.name))}: {reason} ({previous.origin[0]}, {symbol.origin[0]})")
                seen.setdefault(name_key, []).append((owner, symbol))
            seen_header_symbols.update(s.origin for s in profile.symbols if s.origin[0] in profile.guarded)
        # Macro/name-lookup effects can invalidate standalone profiles, even
        # apparently definite collisions (e.g. a macro renames the later symbol).
        status = "unknown" if unknown else "fail" if failures else "pass"
        reasons = tuple(sorted(unknown) + failures)
        prediction = Prediction(status, reasons, time.perf_counter() - started)
        self._cache[key] = prediction
        return prediction
