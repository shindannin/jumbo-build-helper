"""Optional frontend fallback. This mode DOES invoke a compiler on cache misses."""
from dataclasses import dataclass
from pathlib import Path
import time

from .checker import Checker
from .compiler import compile_group


@dataclass(frozen=True)
class HybridPrediction:
    status: str
    reasons: tuple[str, ...]
    elapsed_seconds: float
    method: str
    cache_hit: bool = False
    diagnostics: str = ''


class HybridChecker:
    """Fixed-source session; frontend argv must match the intended build flags.

    Syntax/semantic success does not guarantee code generation or linking success.
    Transient failures are unknown and are not cached.
    """
    def __init__(self, checker: Checker, frontend: list[str] | None = None):
        self.checker = checker
        self.frontend = list(frontend or [*checker.analyzer, '-fsyntax-only', '{source}'])
        if not any('{source}' in arg for arg in self.frontend):
            raise ValueError('frontend command must contain {source}')
        self.calls = 0
        self._cache = {}

    def check(self, paths: list[Path]) -> HybridPrediction:
        started = time.perf_counter()
        key = tuple(p.resolve() for p in paths)
        if key in self._cache:
            p = self._cache[key]
            return HybridPrediction(p.status, p.reasons, time.perf_counter() - started, p.method, True, p.diagnostics)
        quick = self.checker.check(paths)
        if quick.status != 'unknown':
            result = HybridPrediction(quick.status, quick.reasons, time.perf_counter() - started, 'profile')
        else:
            self.calls += 1
            compiled = compile_group(paths, self.frontend, self.checker.timeout)
            status = compiled.status if compiled.status in {'pass', 'fail'} else 'unknown'
            reasons = ('frontend ' + compiled.status,)
            result = HybridPrediction(status, reasons, time.perf_counter() - started, 'frontend', False, compiled.diagnostics)
        if result.status != 'unknown':
            self._cache[key] = result
        return result
