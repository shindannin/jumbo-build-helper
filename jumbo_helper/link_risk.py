"""Predict duplicate external definitions in a saved jumbo partition without compiling."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import json
from pathlib import Path
import re
import time

from .macro_redefinition import MacroRedefinitions
from .export import write_partition_files

# Strip comments and literals as tokens so braces in their contents do not
# change scope. Keep preprocessor lines together (including macro continuations).
_TOKEN = re.compile(
    r'^[ \t]*\#[^\n]*(?:\n(?<=\\\n)[^\n]*)*|//[^\n]*|/\*[\s\S]*?\*/|'
    r'R"(?P<tag>[^\s()\\]{0,16})\([\s\S]*?\)(?P=tag)"|'
    r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|::|\w+|[^\s]', re.M
)
_NAMESPACE = re.compile(r'namespace (\w+(?: :: \w+)*)$')
_BASIC = r"(?:const|constexpr|volatile|unsigned|signed|short|long|int|char|float|double|bool|wchar_t|void|auto|\*)"
_VARIABLE = re.compile(
    rf'(?P<extern>extern )?(?:thread_local )?(?P<type>(?:{_BASIC} )+)(?P<name>[A-Za-z_]\w*)'
    r'(?: \[ (?:\d+ )?\])*'
)
# Explicit class/struct/enum spellings and namespace-qualified non-template types.
_NAMED_VARIABLE = re.compile(
    r'(?P<extern>extern )?(?:thread_local )?(?P<type>(?:(?:const|volatile|constexpr) )*'
    r'(?:(?:struct|class|enum) \w+|[A-Za-z_]\w*(?: :: [A-Za-z_]\w*)+) '
    r'(?:(?:const|volatile|\*) )*)(?P<name>[A-Za-z_]\w*)(?: \[ (?:\d+ )?\])*'
)
_FUNCTION = re.compile(
    rf'(?P<spec>(?:(?:extern|static|inline|constexpr|consteval) )*)'
    rf'(?P<return>(?:{_BASIC} )+)(?P<name>[A-Za-z_]\w*) \( (?P<params>.*?)\)(?: noexcept)?'
)
_PARAMETER = re.compile(rf'(?:{_BASIC}|&)')
_C_LINKAGE = 'extern "C"'
_ANONYMOUS = "(anonymous namespace)"
_INCLUDE = re.compile(r'\s*#\s*include\s*(?:"([^"]+)"|<([^>]+)>)')


def function_signature(text):
    match = _FUNCTION.fullmatch(text)
    if not match:
        return None
    params = []
    arguments = match["params"].strip()
    if arguments not in ("", "void"):
        for arg in arguments.split(" , "):
            words = arg.split()
            if words and words[-1].isidentifier() and not _PARAMETER.fullmatch(words[-1]):
                words.pop()
            if not words or not all(_PARAMETER.fullmatch(w) for w in words):
                return None
            # The cv-qualifiers of a by-value parameter do not affect overloading.
            if "&" not in words:
                start = len(words) - words[::-1].index("*") if "*" in words else 0
                words = words[:start] + [w for w in words[start:] if w not in {"const", "volatile"}]
            params.append(" ".join(words))
    return match["name"] + "(" + ", ".join(params) + ")", set(match["spec"].split())


def file_events(path, *, build_names=False):
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp932", errors="replace")
    scopes = []
    words = []
    events = []
    conditional_depth = 0
    line = 1
    end = 0
    for token in _TOKEN.finditer(text):
        line += text.count("\n", end, token.start())
        number = line
        word = token[0]
        line += word.count("\n")
        end = token.end()
        if word.startswith(("//", "/*")):
            continue
        if word.lstrip().startswith("#"):
            if build_names:
                directive = re.match(r'\s*#\s*(if|ifdef|ifndef|endif)\b', word)
                if directive:
                    conditional_depth += -1 if directive[1] == "endif" else 1
            include = _INCLUDE.match(word)
            if include and None not in scopes and _ANONYMOUS not in scopes:
                events.append(("include", tuple(scopes), include[1] or include[2], bool(include[1]), number))
            continue
        if word in {"{", ";"} and None not in scopes:
            declaration = " ".join(words)
            explicit_c = declaration.startswith(_C_LINKAGE + " ")
            if explicit_c:
                declaration = declaration[len(_C_LINKAGE) + 1:]
            namespace = tuple(s for s in scopes if s != _C_LINKAGE)
            record_build = build_names and not conditional_depth
            function = function_signature(declaration)
            if function:
                signature, specifiers = function
                if record_build and word == "{":
                    events.append(("build_definition", namespace, signature, False, number))
                kind = "function_definition" if word == "{" else "function_declaration"
                if specifiers.intersection({"static", "inline", "constexpr", "consteval"}):
                    kind = "local_or_inline_function"
                if _ANONYMOUS not in scopes:
                    events.append((kind, namespace, signature, explicit_c or _C_LINKAGE in scopes, number))
            declarator, initialized, _ = declaration.partition(" = ")
            # A brace can immediately follow "=" (no initializer tokens yet).
            if declarator.endswith(" ="):
                declarator = declarator[:-2]
                initialized = True
            var = _VARIABLE.fullmatch(declarator) or _NAMED_VARIABLE.fullmatch(declarator)
            if record_build:
                local = declarator.removeprefix("static ")
                build_var = var or _VARIABLE.fullmatch(local) or _NAMED_VARIABLE.fullmatch(local)
                if build_var and (initialized or word == "{" or not (build_var["extern"] or explicit_c)):
                    events.append(("build_definition", namespace, build_var["name"], False, number))
            if var and _ANONYMOUS not in scopes:
                types = var["type"].split()
                # Top-level const qualifies the pointer only after the final star.
                outer = types[len(types) - types[::-1].index("*"):] if "*" in types else types
                internal = "constexpr" in types or ("const" in outer and "volatile" not in outer)
                if word == ";" and not initialized and (var["extern"] or explicit_c):
                    kind = "extern"
                elif var["extern"] or explicit_c or not internal:
                    kind = "external_definition"
                else:
                    kind = "const_definition"
                events.append((kind, namespace, var["name"], explicit_c or _C_LINKAGE in scopes, number))
        if word == "{":
            ns = _NAMESPACE.fullmatch(" ".join(words))
            if words == ["extern", '"C"']:
                scopes.append(_C_LINKAGE)
            elif build_names and words == ["namespace"]:
                scopes.append(_ANONYMOUS)
            else:
                scopes.append(ns[1].replace(" ", "") if ns else None)
        elif word == "}":
            if scopes:
                scopes.pop()
        elif word != ";":
            if None not in scopes:
                words.append(word)
            continue
        words.clear()
    return events


def predict(groups, include_dirs=()):
    return _make_predictor(include_dirs)(groups, {}, None)


def _group_scanner(include_dirs, *, build_names=False):
    @lru_cache(maxsize=None)
    def events_for(path):
        return file_events(path, build_names=True) if build_names else file_events(path)

    @lru_cache(maxsize=None)
    def resolve(parent, name):
        dirs = (parent, *include_dirs) if parent else include_dirs
        for directory in dirs:
            path = directory / name
            if path.is_file():
                return path.resolve()
        return None

    def scan_group(group, on_source, build_duplicates=None):
        definitions = defaultdict(list)
        missing = set()
        seen = set()
        build_owners = {}
        external = {}
        functions = {}
        def visit(path, prefix):
            if path in seen:
                return
            seen.add(path)
            if on_source:
                on_source(source_index, len(group), source, path)
            for kind, scope, name, flag, line in events_for(path):
                scope_path = prefix + scope
                namespace = tuple(s for s in scope_path if s != _C_LINKAGE)
                if kind == "include":
                    header = resolve(path.parent if flag else None, name)
                    if header:
                        visit(header, scope_path)
                    else:
                        missing.add(name)
                    continue
                symbol = "::".join((*namespace, name))
                if kind == "build_definition":
                    if path == source and build_duplicates is not None:
                        if build_owners.setdefault(symbol, source) != source:
                            build_duplicates.add(symbol)
                    continue
                site = {"path": str(path), "line": line, "source": str(source)}
                if kind in {"function_declaration", "function_definition", "local_or_inline_function"}:
                    previous = functions.get(symbol)
                    if previous and previous[0] == "local_or_inline_function":
                        continue
                    linkage_c = flag or _C_LINKAGE in prefix or (previous is not None and previous[1])
                    functions[symbol] = (kind, linkage_c, site)
                    if kind == "function_definition":
                        key = 'extern "C" ' + name.split("(")[0] if linkage_c else symbol
                        definitions[key].append({**site,
                                                 "prior_declaration": previous[2] if previous else None})
                else:
                    previous = external.get(symbol)
                    linkage_c = flag or _C_LINKAGE in prefix or (previous is not None and previous[0])
                    if kind == "extern":
                        external[symbol] = (linkage_c, site)
                    elif kind == "external_definition" or previous:
                        key = 'extern "C" ' + name if linkage_c else symbol
                        definitions[key].append({**site,
                                                 "prior_declaration": previous[1] if previous else None})
                        external.setdefault(symbol, (linkage_c, site))
        for source_index, source in enumerate(group, 1):
            visit(source, ())
        return definitions, missing

    return scan_group


class CandidateLinkScreen:
    """Count external-symbol owners across groups; group member order matters."""
    def __init__(self, include_dirs, *, macro_errors=False):
        scan = _group_scanner(include_dirs, build_names=True)
        redefinitions = MacroRedefinitions() if macro_errors else None

        @lru_cache(maxsize=256)
        def symbols(group):
            duplicates = set()
            definitions, _ = scan(group, None, duplicates)
            return frozenset(definitions), bool(duplicates or (redefinitions and redefinitions.conflict(group)))

        self.symbols = symbols
        self.groups = {}
        self.owners = {}
        self.duplicates = set()
        self.build_conflicts = set()
        self.build_rejections = 0
        self.checks = self.rejections = 0
        self.seconds = 0.0

    def reorder_trials(self, partition):
        # Snapshot indices before later checks update the owner counts.
        indices = [i for i, group in enumerate(partition)
                   if len(group) > 1 and not self.groups[group].isdisjoint(self.duplicates)]
        return (partition[:i] + (partition[i][::-1],) + partition[i + 1:] for i in indices)

    def allows(self, partition, compiled=None):
        started = time.perf_counter()
        requested = set(partition)
        for group in self.groups.keys() - requested:
            self.build_conflicts.discard(group)
            for symbol in self.groups.pop(group):
                count = self.owners[symbol] - 1
                if count < 2:
                    self.duplicates.discard(symbol)
                if count:
                    self.owners[symbol] = count
                else:
                    del self.owners[symbol]
        for group in requested - self.groups.keys():
            symbols, build_conflict = self.symbols(group)
            self.groups[group] = symbols
            if build_conflict:
                self.build_conflicts.add(group)
            for symbol in symbols:
                count = self.owners.get(symbol, 0) + 1
                self.owners[symbol] = count
                if count == 2:
                    self.duplicates.add(symbol)
        self.checks += 1
        build_rejected = any(compiled is None or compiled.get(g) != "pass" for g in self.build_conflicts)
        self.build_rejections += build_rejected
        rejected = build_rejected or bool(self.duplicates)
        self.rejections += rejected
        self.seconds += time.perf_counter() - started
        return not rejected


def _make_predictor(include_dirs, pool=None):
    scan_group = _group_scanner(include_dirs)

    def evaluate(groups, cache, new_cache, on_group=None, wanted=None):
        definitions = defaultdict(list)
        missing = set()
        def scan(index, key):
            on_source = on_group(index, len(groups)) if on_group else None
            return scan_group(key, on_source)

        keys = [tuple(group) for group in groups]
        pending = {}
        if pool:
            pending = {key: pool.submit(scan, index, key) for index, key in enumerate(keys)
                       if key not in cache}
        for index, key in enumerate(keys):
            snapshot = cache.get(key)
            if snapshot is None:
                snapshot = pending.pop(key).result() if pool else scan(index, key)
            if new_cache is not None:
                new_cache[key] = snapshot
            sites, unresolved = snapshot
            missing.update(unresolved)
            for symbol, entries in sites.items():
                if wanted is None or symbol in wanted:
                    definitions[symbol].append((index, entries))
        collisions = []
        for name, owners in definitions.items():
            if len(owners) > 1:
                sites = [dict(entry, group_index=index) for index, entries in owners for entry in entries]
                collisions.append({"symbol": name, "definitions": sites})
        collisions.sort(key=lambda item: item["symbol"])
        return {"prediction": "duplicate_risk" if collisions else "no_match", "verified": False,
                "collisions": collisions, "unresolved_includes": sorted(missing)}

    return evaluate


def _risk_sites(report):
    # Group indices shift after a split. Compare stable source locations.
    return {(item["symbol"], site["source"], site["path"], site["line"])
            for item in report["collisions"] for site in item["definitions"]}


def repair_partition(groups, include_dirs, on_progress=None, *, workers=1):
    if workers == 1:
        return _repair(groups, _make_predictor(include_dirs), on_progress)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return _repair(groups, _make_predictor(include_dirs, pool), on_progress)


def _repair(groups, evaluate, on_progress):
    def tracking(label):
        if not on_progress:
            return None
        def group_progress(index, count):
            detail = f'{label} group={index + 1}/{count}'
            on_progress(detail)
            def visiting(number, total, source, path):
                item = f'{detail} source={number}/{total} {source.name}'
                if path != source:
                    item += f' header={path}'
                on_progress(item)
            return visiting
        return group_progress

    cache = {}
    report = evaluate(groups, {}, cache, tracking('scan'))
    cuts = []
    original_count = len(report["collisions"])
    while report["collisions"]:
        original_sites = _risk_sites(report)
        candidates = {}
        for collision in report["collisions"]:
            for site in collision["definitions"]:
                prior = site["prior_declaration"]
                if prior and prior["source"] != site["source"]:
                    index = site["group_index"]
                    offset = groups[index].index(Path(site["source"]))
                    candidates[index, offset] = collision["symbol"]
        for attempt, ((index, offset), symbol) in enumerate(candidates.items(), 1):
            group = groups[index]
            trial = groups[:index] + [group[:offset], group[offset:]] + groups[index+1:]
            trial_cache = {}
            label = f'cuts={len(cuts)} trial={attempt}/{len(candidates)}'
            checked = evaluate(trial, cache, trial_cache, tracking(label))
            if _risk_sites(checked) < original_sites:
                cuts.append({"symbol": symbol, "before_source": str(group[offset])})
                report, groups, cache = checked, trial, trial_cache
                break
        else:
            break

    if report["collisions"]:
        singles = [[source] for group in groups for source in group]
        baseline = evaluate(singles, cache, None, tracking("baseline"),
                            wanted={item["symbol"] for item in report["collisions"]})
        persistent = {item["symbol"] for item in baseline["collisions"]}
        for item in report["collisions"]:
            item["review"] = ("also_predicted_in_original_sources" if item["symbol"] in persistent
                              else "no_improving_cut_found")
    report["repair"] = {"original_risk_count": original_count, "cuts": cuts,
                        "remaining_risk_count": len(report["collisions"])}
    return groups, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("partition", type=Path, help="result JSON or exported manifest.json")
    parser.add_argument("-I", dest="includes", type=Path, action="append", default=[],
                        help="header search directory (repeatable)")
    parser.add_argument("--repair-dir", type=Path, help="split risky groups and export a clean heuristic candidate to a new directory")
    args = parser.parse_args()
    try:
        data = json.loads(args.partition.read_text(encoding="utf-8-sig"))
        groups = data.get("best_groups", data.get("groups")) if isinstance(data, dict) else None
        if not isinstance(groups, list) or not groups:
            raise ValueError("expected best_groups or groups from a saved partition")
        for group in groups:
            if not isinstance(group, list) or not group or not all(isinstance(p, str) and Path(p).is_absolute() for p in group):
                raise ValueError("expected nonempty groups of absolute source paths")
        groups = [[Path(p) for p in group] for group in groups]
        if args.repair_dir:
            if args.repair_dir.exists():
                raise ValueError(f"output directory already exists: {args.repair_dir}")
            if len({p for group in groups for p in group}) != sum(map(len, groups)):
                raise ValueError("duplicate source in partition")
            groups, report = repair_partition(groups, args.includes)
            if not report["collisions"]:
                config = data.get("configuration", {})
                write_partition_files(groups, args.repair_dir, data.get("standalone_sources", []),
                                      data.get("compiler_template", config.get("compiler")), verified=False,
                                      working_directory=data.get("working_directory", config.get("working_directory")))
                report["repair"]["manifest"] = str((args.repair_dir / "manifest.json").resolve())
        else:
            report = predict(groups, args.includes)
    except (ValueError, OSError) as exc:
        parser.exit(2, str(exc) + "\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(bool(report["collisions"]))


if __name__ == "__main__":
    raise SystemExit(main())
