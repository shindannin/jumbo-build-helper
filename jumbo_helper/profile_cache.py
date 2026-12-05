"""JSON preparation cache; validate inputs before reusing a local profile."""
from dataclasses import asdict
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import zlib
from .checker import Profile, Symbol


class ProfileCache:
    def __init__(self, directory, analyzer):
        self.directory = Path(directory)
        self.analyzer = list(analyzer)
        self.hashes = {}
        self._texts, self._symbols = {}, {}
        executable = Path(shutil.which(self.analyzer[0]) or self.analyzer[0]).resolve()
        stat = executable.stat()
        self.identity = [str(executable), stat.st_size, stat.st_mtime_ns]
        self.environment = {key: os.environ.get(key) for key in (
            'CPATH', 'CPLUS_INCLUDE_PATH', 'C_INCLUDE_PATH', 'SDKROOT',
            'GCC_EXEC_PREFIX', 'COMPILER_PATH', 'SOURCE_DATE_EPOCH',
            'INCLUDE', 'PATH', 'VCToolsInstallDir', 'VCINSTALLDIR',
            'WindowsSdkDir', 'WindowsSDKVersion', 'UniversalCRTSdkDir',
            'UCRTVersion')}

    def filename(self, path):
        key = json.dumps([str(path), self.analyzer, self.identity, str(Path.cwd()), self.environment]).encode()
        return self.directory / (hashlib.sha256(key).hexdigest() + '.json.gz')

    def save(self, profile):
        data = {'schema': 3, 'lookup_facts': profile.lookup_facts, 'analyzer': self.analyzer, 'path': str(profile.path),
                'symbols': [asdict(s) for s in profile.symbols],
                'texts': {str(k): v for k, v in profile.texts.items()},
                'guard_names': {str(k): v for k, v in profile.guard_names.items()},
                'fingerprints': {str(k): v for k, v in profile.fingerprints.items()},
                'elapsed_seconds': profile.elapsed_seconds}
        for name in ['guarded', 'writes', 'reads', 'risks', 'references']:
            data[name] = sorted(getattr(profile, name))
        self.directory.mkdir(parents=True, exist_ok=True)
        target = self.filename(profile.path)
        temporary = target.with_suffix('.tmp')
        temporary.write_bytes(gzip.compress(json.dumps(data).encode(), compresslevel=1))
        temporary.replace(target)

    def load(self, path):
        try:
            data = json.loads(gzip.decompress(self.filename(path).read_bytes()))
            if data['schema'] != 3 or data['analyzer'] != self.analyzer or data['path'] != str(path):
                return None
            for name, expected in data['fingerprints'].items():
                if name not in self.hashes:
                    self.hashes[name] = hashlib.sha256(Path(name).read_text(encoding='utf-8', errors='replace').encode()).hexdigest()
                if self.hashes[name] != expected:
                    return None
            symbols = []
            for item in data['symbols']:
                for key in ['scope', 'parameters', 'defaults', 'origin']:
                    item[key] = tuple(item[key])
                symbol=Symbol(**item)
                symbols.append(self._symbols.setdefault(symbol,symbol))
            return Profile(path=Path(data['path']), symbols=symbols,
                texts={Path(k): self._texts.setdefault((k,data['fingerprints'][k]),v) for k,v in data['texts'].items()},
                guard_names={Path(k): v for k, v in data['guard_names'].items()},
                fingerprints={Path(k): v for k, v in data['fingerprints'].items()},
                elapsed_seconds=data['elapsed_seconds'],
                references=frozenset(data['references']),
                lookup_facts=tuple(tuple(f) for f in data['lookup_facts']),
                **{k: set(data[k]) for k in ['guarded', 'writes', 'reads', 'risks']})
        except (OSError, ValueError, KeyError, TypeError, EOFError, zlib.error):
            return None
