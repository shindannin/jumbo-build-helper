"""Stable JBH codes describe observed diagnostics, not inferred source defects."""
import argparse
import io
import re
from pathlib import Path

# Only inspect compiler diagnostic lines, not echoed source text or notes.
_MSVC_ERROR = re.compile(r":\s*(?:fatal\s+error|error|エラー|致命的なエラー)\s+(C\d{4})\b", re.I)
_GNU_ERROR = re.compile(r":\s*(?:fatal )?error:\s*(.*)", re.I)


# Specific declaration mismatches precede generic "redefinition" messages.
_RULES = [
    ("JBH-C114", set(), r"^(?:too (?:few|many) arguments (?:provided|passed) to function-like macro invocation|macro .+ requires \d+ arguments?, but only \d+ given|macro .+ passed \d+ arguments?, but takes just \d+)"),
    ("JBH-C115", set(), r"^(?:assigning to .* (?:discards qualifiers|from incompatible type)|no viable conversion from |invalid conversion from )"),
    ("JBH-C116", set(), r"^no matching (?:constructor for initialization of |function for call to )"),
    ("JBH-C117", set(), r"^(?:no member named |member reference base type .* is not a structure or union)"),
    ("JBH-C104", {"C2572"}, r"default argument (?:given|for)|redefinition of default argument"),
    ("JBH-C105", {"C2382", "C2475"}, r"exception specifi(?:er|cation)|(?:constexpr|non-constexpr) declaration of .* follows|differs in .*constexpr.* from previous declaration"),
    ("JBH-C106", {"C2732"}, r"different language linkage|conflicting declaration .* linkage|static declaration .* follows non-static|was declared .*extern.* and later .*static"),
    ("JBH-C107", {"C2371", "C2556", "C2733"}, r"differ only in their return type|ambiguating new declaration|redeclaration .* with a different type|type alias redefinition with different types|conflicting (?:types|declaration)"),
    ("JBH-C108", {"C2365", "C2377", "C2378", "C2757", "C2869"}, r"different kind of (?:entity|symbol)|conflicts with a previous declaration"),
    ("JBH-C109", {"C3431", "C3433"}, r"tag type that does not match|different underlying type|previously declared as (?:scoped|unscoped)|scoped/unscoped mismatch|tag used in naming|referred to as (?:.enum.|.struct.|enum)"),
    ("JBH-C110", {"C2607", "C2338"}, r"static assertion failed"),
    ("JBH-C111", {"C2065", "C4430"}, r"unknown type name|does not name a type|must use .* tag to refer to type|undeclared identifier|^a type specifier is required for all declarations"),
    ("JBH-C112", {"C2062", "C2143", "C2146", "C2447", "C2632"}, r"^expected (?:unqualified-id|identifier|member name|[‘'\"])|multiple types in one declaration|cannot combine with previous .* declaration specifier"),
    ("JBH-C113", {"C1189"}, r"^#error(?:\s|$)"),
    ("JBH-C101", {"C4005"}, r"macro redefined|redefined.*\[-W.*macro-redefined|[‘'\"“].+?[’'\"”] redefined"),
    ("JBH-C102", {"C2011", "C2084", "C2374", "C2086", "C2953"}, r"\b(?:redefinition|multiple definition) of\b|^duplicate member |^symbol .+ is already defined$"),
    ("JBH-C103", {"C2668", "C2872"}, r"\bambiguous\b|^reference to overloaded function could not be resolved"),
]
_RULES = [(code, native, re.compile(pattern)) for code, native, pattern in _RULES]
_ERROR_DIRECTIVE = re.compile(r"^\s*(?:\d+\s*\|\s*)?#\s*error\b")


def compile_codes(diagnostics, source_count):
    if source_count == 1:
        return ["JBH-C000"]
    codes = set()
    lines = diagnostics.splitlines()
    for index, line in enumerate(lines):
        msvc = _MSVC_ERROR.search(line)
        gnu = _GNU_ERROR.search(line)
        if not (msvc or gnu):
            continue
        # Clang prints the user-supplied #error text as the entire message.
        # Require its echoed directive, not just a keyword in that message.
        if gnu and index + 1 < len(lines) and _ERROR_DIRECTIVE.match(lines[index + 1]):
            codes.add("JBH-C113")
            continue
        for code, native, pattern in _RULES:
            if (msvc and msvc[1] in native) or (gnu and pattern.search(gnu[1])):
                codes.add(code)
                break
    return sorted(codes) or ["JBH-C199"]


_NATIVE_LINK = re.compile(r"(?:^|:\s*|\b(?:error|warning|エラー|警告)\s+)LNK(?:2005|4006)\s*:", re.I)
_OTHER_DUPLICATE = re.compile(r"(?:^|:\s*)(?:multiple definition of\s|duplicate symbol(?:\s|:\s))", re.I)
_JUMBO_OBJ = re.compile(r"(?<![\w.-])jumbo_?(\d+)(?:\.(?:cc|cpp|cxx))?\.(?:obj|o)(?![\w.-])", re.I)


def jumbo_indices(line):
    return {int(number) for number in _JUMBO_OBJ.findall(line)}


def link_code(line):
    if not (_NATIVE_LINK.search(line) or _OTHER_DUPLICATE.search(line)):
        return None
    return "JBH-L201" if len(jumbo_indices(line)) >= 2 else "JBH-L200"


class DuplicateLog:
    """Keep duplicate diagnostics with their object locations (LLD prints these on later lines)."""
    def __init__(self):
        self.records = {}
        self.pending = []

    def _finish_record(self):
        if self.pending:
            self.records['\n'.join(self.pending)] = None
            self.pending.clear()

    def feed(self, line):
        line = line.strip()
        if self.pending:
            location = re.sub(r'^\d+>\s*', '', line)
            if (location.startswith('>>>') or location.endswith(': first defined here')
                    or re.fullmatch(r'.+\.(?:obj|o)\)?', location, re.I)):
                self.pending.append(location)
                return
        self._finish_record()
        if _OTHER_DUPLICATE.search(line):
            self.pending.append(line)
        elif _NATIVE_LINK.search(line):
            self.records[line] = None

    def finish(self):
        self._finish_record()
        return list(self.records)


def read_duplicate_log(path):
    log = DuplicateLog()
    with Path(path).open('rb') as data:
        bom = data.read(2)
        data.seek(0)
        if bom in (b'\xff\xfe', b'\xfe\xff'):
            with io.TextIOWrapper(data, encoding='utf-16') as stream:
                for line in stream:
                    log.feed(line)
        else:
            for raw in data:
                try:
                    line = raw.decode('utf-8-sig')
                except UnicodeDecodeError:
                    line = raw.decode('cp932', errors='replace')
                log.feed(line)
    return log.finish()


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
