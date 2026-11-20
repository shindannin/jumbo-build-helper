"""Stable JBH codes describe observed diagnostics, not inferred source defects."""
import argparse
import re
from pathlib import Path

# Only inspect compiler diagnostic lines, not echoed source text or notes.
_MSVC_ERROR = re.compile(r":\s*(?:fatal\s+error|error|エラー|致命的なエラー)\s+(C\d{4})\b", re.I)
_GNU_ERROR = re.compile(r":\s*(?:fatal )?error:\s*(.*)", re.I)


def compile_codes(diagnostics, source_count):
    codes = set()
    if source_count == 1:
        return ["JBH-C000"]
    for line in diagnostics.splitlines():
        msvc = _MSVC_ERROR.search(line)
        native = msvc[1] if msvc else ""
        gnu = _GNU_ERROR.search(line)
        message = gnu[1] if gnu else ""
        if native == "C4005" or re.search(r"(?:macro redefined|redefined.*\[-W.*macro-redefined|[‘'\"“].+?[’'\"”] redefined)", message):
            codes.add("JBH-C101")
        elif native in {"C2011", "C2084", "C2374", "C2086"} or re.search(r"\bredefinition of\b", message):
            codes.add("JBH-C102")
        elif native in {"C2668", "C2872"} or re.search(r"\bambiguous\b", message):
            codes.add("JBH-C103")
    return sorted(codes) or ["JBH-C199"]


_NATIVE_LINK = re.compile(r"\b(?:error|warning|エラー|警告)\s+(LNK(?:2005|4006))\s*:", re.I)
_JUMBO_OBJ = re.compile(r"(?<![\w.-])jumbo_?\d+\.(?:obj|o)\b", re.I)


def link_code(line):
    if not (_NATIVE_LINK.search(line) or re.search(r"(?:^|:\s)(?:multiple definition of|duplicate symbol:)\s", line)):
        return None
    objects = {name.lower() for name in _JUMBO_OBJ.findall(line)}
    if len(objects) >= 2:
        return "JBH-L201"
    return "JBH-L200"


def main():
    parser = argparse.ArgumentParser(description="Annotate duplicate-symbol messages from a saved linker/librarian text log.")
    parser.add_argument("log", type=Path)
    args = parser.parse_args()
    try:
        data = args.log.read_bytes()
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            content = data.decode("utf-16")
        else:
            try:
                content = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                content = data.decode("cp932", errors="replace")
    except OSError as exc:
        parser.exit(2, str(exc) + "\n")
    count = 0
    for number, line in enumerate(content.splitlines(), 1):
        code = link_code(line)
        if code:
            print(f"[{code}] {args.log.name}:{number} {line}")
            count += 1
    print(f"Duplicate-symbol diagnostics: {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
