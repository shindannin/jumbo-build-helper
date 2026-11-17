"""External compile commands. Never execute through a shell."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import subprocess
import os
import locale
import tempfile
import time


@dataclass(frozen=True)
class Compilation:
    status: str  # pass / fail / timeout / error
    seconds: float
    diagnostics: str


def _invoke(source: Path, obj: Path, command: list[str], timeout: float, started: float) -> Compilation:
    if not any("{source}" in arg for arg in command):
        raise ValueError("compiler command must contain {source}")
    argv = [arg.replace("{source}", str(source)).replace("{object}", str(obj))
            .replace("{workdir}", str(obj.parent)).replace("{pdb}", str(obj.parent / 'compiler.pdb')) for arg in command]
    try:
        result = subprocess.run(argv, capture_output=True, text=True, errors='replace', timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        def decoded(value):
            return value.decode(locale.getpreferredencoding(False),errors='replace') if isinstance(value,bytes) else value or ''
        return Compilation("timeout", time.perf_counter() - started,
                           "compile timed out\n"+decoded(exc.stdout)+decoded(exc.stderr))
    except OSError as exc:
        return Compilation("error", time.perf_counter() - started, argv[0]+': '+str(exc))
    return Compilation("pass" if result.returncode == 0 else "fail", time.perf_counter() - started, result.stdout + result.stderr)


def compile_source(path: Path, command: list[str], timeout: float = 60) -> Compilation:
    """Compile the original main file (include depth zero), for fixture baselines."""
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="jbh-baseline-") as tmp:
        return _invoke(path.resolve(), Path(tmp) / ('source.obj' if os.name=='nt' else 'source.o'), command, timeout, started)


def compile_group(paths: list[Path], command: list[str], timeout: float = 60) -> Compilation:
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="jbh-compile-") as tmp:
        source = Path(tmp) / "jumbo.cpp"
        source.write_text("".join('#include "' + p.resolve().as_posix().replace('"', '\\"') + '"\n' for p in paths), encoding='utf-8')
        return _invoke(source, Path(tmp) / ('jumbo.obj' if os.name=='nt' else 'jumbo.o'), command, timeout, started)
