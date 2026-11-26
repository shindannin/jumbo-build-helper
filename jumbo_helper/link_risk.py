"""Predict duplicate external definitions in a saved jumbo partition without compiling."""
import argparse
from collections import defaultdict
from functools import lru_cache
import json
from pathlib import Path
import re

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
_FUNCTION = re.compile(
    rf'(?P<spec>(?:(?:extern|static|inline|constexpr|consteval) )*)'
    rf'(?P<return>(?:{_BASIC} )+)(?P<name>[A-Za-z_]\w*) \( (?P<params>.*?)\)(?: noexcept)?'
)
_PARAMETER = re.compile(rf'(?:{_BASIC}|&)')
_C_LINKAGE = 'extern "C"'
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


def file_events(path):
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp932", errors="replace")
    scopes = []
    words = []
    events = []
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
            include = _INCLUDE.match(word)
            if include and None not in scopes:
                events.append(("include", tuple(scopes), include[1] or include[2], bool(include[1]), number))
            continue
        if word in {"{", ";"} and None not in scopes:
            declaration = " ".join(words)
            explicit_c = declaration.startswith(_C_LINKAGE + " ")
            if explicit_c:
                declaration = declaration[len(_C_LINKAGE) + 1:]
            namespace = tuple(s for s in scopes if s != _C_LINKAGE)
            function = function_signature(declaration)
            if function:
                signature, specifiers = function
                kind = "function_definition" if word == "{" else "function_declaration"
                if specifiers.intersection({"static", "inline", "constexpr", "consteval"}):
                    kind = "local_or_inline_function"
                events.append((kind, namespace, signature, explicit_c or _C_LINKAGE in scopes, number))
            split = words.index("=") if "=" in words else len(words)
            var = _VARIABLE.fullmatch(" ".join(words[:split]))
            if var:
                types = var["type"].split()
                # Top-level const qualifies the pointer only after the final star.
                outer = types[len(types) - types[::-1].index("*"):] if "*" in types else types
                internal = "constexpr" in types or ("const" in outer and "volatile" not in outer)
                if word == ";" and split == len(words) and var["extern"]:
                    kind = "extern"
                elif var["extern"] or not internal:
                    kind = "external_definition"
                else:
                    kind = "const_definition"
                events.append((kind, namespace, var["name"], False, number))
        if word == "{":
            ns = _NAMESPACE.fullmatch(" ".join(words))
            if words == ["extern", '"C"']:
                scopes.append(_C_LINKAGE)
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
    events_for = lru_cache(maxsize=None)(file_events)
    definitions = defaultdict(list)
    missing = set()
    for index, group in enumerate(groups):
        seen = set()
        external = {}
        functions = {}
        def visit(path, prefix):
            if path in seen:
                return
            seen.add(path)
            for kind, scope, name, flag, line in events_for(path):
                scope_path = prefix + scope
                namespace = tuple(s for s in scope_path if s != _C_LINKAGE)
                if kind == "include":
                    dirs = (path.parent, *include_dirs) if flag else include_dirs
                    header = next((d / name for d in dirs if (d / name).is_file()), None)
                    if header:
                        visit(header.resolve(), scope_path)
                    else:
                        missing.add(name)
                    continue
                symbol = "::".join((*namespace, name))
                site = {"path": str(path), "line": line}
                if kind in {"function_declaration", "function_definition", "local_or_inline_function"}:
                    previous = functions.get(symbol)
                    if previous and previous[0] == "local_or_inline_function":
                        continue
                    linkage_c = flag or _C_LINKAGE in prefix or (previous is not None and previous[1])
                    functions[symbol] = (kind, linkage_c, site)
                    if kind == "function_definition":
                        key = 'extern "C" ' + name.split("(")[0] if linkage_c else symbol
                        definitions[key].append({"group_index": index, **site,
                                                 "prior_declaration": previous[2] if previous else None})
                elif kind == "extern":
                    external[symbol] = site
                elif kind == "external_definition" or symbol in external:
                    definitions[symbol].append({"group_index": index, **site,
                                                "prior_declaration": external.get(symbol)})
                    external.setdefault(symbol, site)
        for source in group:
            visit(source, ())
    collisions = [{"symbol": name, "definitions": sites} for name, sites in sorted(definitions.items())
                  if len({site["group_index"] for site in sites}) > 1]
    return {"prediction": "duplicate_risk" if collisions else "no_match", "verified": False,
            "collisions": collisions, "unresolved_includes": sorted(missing)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("partition", type=Path, help="result JSON or exported manifest.json")
    parser.add_argument("-I", dest="includes", type=Path, action="append", default=[],
                        help="header search directory (repeatable)")
    args = parser.parse_args()
    try:
        data = json.loads(args.partition.read_text(encoding="utf-8-sig"))
        groups = data.get("best_groups", data.get("groups")) if isinstance(data, dict) else None
        if not isinstance(groups, list) or not groups:
            raise ValueError("expected best_groups or groups from a saved partition")
        for group in groups:
            if not isinstance(group, list) or not group or not all(isinstance(p, str) and Path(p).is_absolute() for p in group):
                raise ValueError("expected nonempty groups of absolute source paths")
        report = predict([[Path(p) for p in group] for group in groups], args.includes)
    except (ValueError, OSError) as exc:
        parser.exit(2, str(exc) + "\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(bool(report["collisions"]))


if __name__ == "__main__":
    raise SystemExit(main())
