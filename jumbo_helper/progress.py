"""Thread-safe, flushed progress on stderr and in a persistent UTF-8 log."""
from datetime import datetime
from pathlib import Path
import sys
import threading
import time


class ProgressLog:
    def __init__(self, path, interval=10):
        self.started = time.monotonic()
        self.interval = interval
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.stage = 'starting'
        self.active = {}
        self.completed = 0
        self.failed = 0
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.output = path.open('a', encoding='utf-8')
        self.write('RUN START ' + datetime.now().isoformat(timespec='seconds'))
        self.thread = threading.Thread(target=self._heartbeat, daemon=True)
        self.thread.start()

    def write(self, message):
        with self.lock:
            line = f'[{time.monotonic()-self.started:8.1f}s] {message}\n'
            self.output.write(line)
            self.output.flush()
            # Windows consoles may not represent every character in a path.
            encoding = getattr(sys.stderr, 'encoding', None) or 'utf-8'
            sys.stderr.write(line.encode(encoding, errors='backslashreplace').decode(encoding))
            sys.stderr.flush()

    def phase(self, message):
        with self.lock:
            self.stage = message
            self.write('PHASE ' + message)

    def event(self, event):
        with self.lock:
            sources = tuple(event['sources'])
            if event['event'] == 'compile_start':
                self.active[sources] = time.monotonic()
                self.write('COMPILE START\n  ' + '\n  '.join(sources))
            else:
                self.active.pop(sources, None)
                self.completed += 1
                self.failed += event['status'] != 'pass'
                self.write(f"COMPILE {event['status'].upper()} ({event['seconds']:.2f}s)\n  "
                           + '\n  '.join(sources)
                           + ('\n' + event['diagnostics'].rstrip() if event['diagnostics'] else ''))

    def _heartbeat(self):
        while not self.stop.wait(self.interval):
            with self.lock:
                detail = ''.join(f'\n  running {time.monotonic()-start:.1f}s: ' + ', '.join(paths)
                                 for paths, start in self.active.items())
                self.write(f'WORKING {self.stage}; compile completed={self.completed}, '
                           f'failed={self.failed}, active={len(self.active)}' + detail)

    def close(self):
        self.stop.set()
        self.thread.join()
        self.output.close()
