"""Explain observed multi-source compile failures using the verified partition."""
import os
import re
from pathlib import Path

_LOCATION = re.compile(
    r"^\s*(?P<file>.+?)(?:\((?P<msvc>\d+)(?:,\d+)?\)|:(?P<unix>\d+)(?::\d+)?):\s*(?P<message>.+)$"
)


def _source_line(path, number):
    try:
        data = Path(path).read_bytes()
        try:
            lines = data.decode("utf-8-sig").splitlines()
        except UnicodeDecodeError:
            lines = data.decode("cp932", errors="replace").splitlines()
        return lines[number - 1] if 0 < number <= len(lines) else None
    except OSError:
        return None


def explain_conflicts(result):
    checks = result["checks"]
    singles = {c["sources"][0]: c["status"] for c in checks if len(c["sources"]) == 1}
    final_group = {path: index for index, group in enumerate(result["best_groups"])
                   for path in group}
    cases = []
    line_cache = {}
    for index, check in enumerate(checks):
        sources = check["sources"]
        if check["status"] != "fail" or len(sources) < 2:
            continue
        members = {os.path.normcase(os.path.normpath(path)): path for path in sources}
        locations = []
        for diagnostic in check["diagnostics"].splitlines():
            match = _LOCATION.match(diagnostic)
            if not match:
                continue
            filename = os.path.normcase(os.path.normpath(match["file"].strip()))
            path = members.get(filename)
            if path is None:
                continue
            number = int(match["msvc"] or match["unix"])
            key = (path, number)
            if key not in line_cache:
                line_cache[key] = _source_line(path, number)
            locations.append({"path": path, "line": number, "code": line_cache[key],
                              "message": match["message"]})
        cases.append({"check_index": index, "sources": sources,
                      "singleton_status": [singles.get(path, "unchecked") for path in sources],
                      "final_group_indices": [final_group.get(path) for path in sources],
                      "locations": locations})
    return cases
