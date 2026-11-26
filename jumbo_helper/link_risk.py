"""Predict duplicate external variables in a saved jumbo partition without compiling."""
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
_VARIABLE = re.compile(
    r'(?P<extern>extern )?(?P<type>(?:(?:const|constexpr|volatile|unsigned|signed|short|long|'
    r'int|char|float|double|bool|wchar_t|auto|\*) )+)(?P<name>[A-Za-z_]\w*)$'
)
_INCLUDE = re.compile(r'\s*#\s*include\s*(?:"([^"]+)"|<([^>]+)>)')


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
        if word == "{":
            ns = _NAMESPACE.fullmatch(" ".join(words))
            scopes.append(ns[1].replace(" ", "") if ns else None)
        elif word == "}":
            if scopes:
                scopes.pop()
        elif word == ";" and words and None not in scopes:
            split = words.index("=") if "=" in words else len(words)
            var = _VARIABLE.fullmatch(" ".join(words[:split]))
            if var:
                types = var["type"].split()
                # Top-level const qualifies the pointer only after the final star.
                outer = types[len(types) - types[::-1].index("*"):] if "*" in types else types
                internal = "constexpr" in types or ("const" in outer and "volatile" not in outer)
                if split == len(words) and var["extern"]:
                    kind = "extern"
                elif var["extern"] or not internal:
                    kind = "external_definition"
                else:
                    kind = "const_definition"
                events.append((kind, tuple(scopes), var["name"], False, number))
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
        def visit(path, prefix):
            if path in seen:
                return
            seen.add(path)
            for kind, scope, name, quoted, line in events_for(path):
                namespace = prefix + scope
                if kind == "include":
                    dirs = (path.parent, *include_dirs) if quoted else include_dirs
                    header = next((d / name for d in dirs if (d / name).is_file()), None)
                    if header:
                        visit(header.resolve(), namespace)
                    else:
                        missing.add(name)
                    continue
                symbol = "::".join((*namespace, name))
                site = {"path": str(path), "line": line}
                if kind == "extern":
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
