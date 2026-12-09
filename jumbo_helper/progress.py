"""Thread-safe, flushed progress on stderr and in a persistent UTF-8 log."""
from .diagnostics import compile_codes
from .msbuild_processes import compiler_count
from datetime import datetime
from pathlib import Path, PureWindowsPath
import os
import sys
import threading
from importlib.metadata import PackageNotFoundError, version
import time


class ProgressLog:
    def __init__(self, path, interval=10, console='auto', workers=8, link_report=False):
        self.workers = workers
        self.started = time.monotonic()
        self.interval = interval
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.steps = []
        self.step_prefix = ''
        self.step_number = 0
        self.stage = 'starting'
        self.detail = ''
        self.phase_started = self.last_activity = self.started
        self.observations = self.logged_observations = 0
        self.build_log = None
        self.build_bytes = 0
        self.build_pid = None
        self.build_count = None
        self.build_round = 0
        self.build_attempt = 1
        self.build_inputs = None
        self.build_seen = set()
        self.build_part = "setup"
        self.phase_completed = 0
        self.active = {}
        self.completed = 0
        self.failed = 0
        self.search = None
        self.search_updated = 0.0
        self.initial_total = 0
        self.analysis_total = 0
        self.analysis_done = 0
        self.kind = 'startup'
        self.live = console != 'scroll' and sys.stderr.isatty()
        self.finished = False
        self.last_render = 0.0
        self.line_width = 0
        self.log_path = str(Path(path).resolve())
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.output = path.open('a', encoding='utf-8')
        self.link_report = None
        self.link_strategy = ''
        self.stall_sample_at = None
        self.caller_thread = threading.get_ident()
        if link_report:
            stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
            report_path = path.with_name(f'{path.stem}.link-{stamp}-{os.getpid()}.log')
            self.link_report = report_path.open('x', encoding='utf-8')
            self.write(f'LINK REPORT {report_path}')
            try:
                release = version('jumbo-build-helper')
            except PackageNotFoundError:
                release = 'source checkout'
            self.write(f'LINK ENV installed_version={release} python={sys.version.split()[0]} '
                       f'os={sys.platform} pid={os.getpid()}')
        self.write('RUN START ' + datetime.now().isoformat(timespec='seconds'))
        self.thread = threading.Thread(target=self._heartbeat, daemon=True)
        self.thread.start()

    def write(self, message):
        with self.lock:
            line = f'[{time.monotonic()-self.started:8.1f}s] {self.step_prefix}{message}\n'
            self.output.write(line)
            self.output.flush()
            if self.link_report and (message.startswith(('LINK ', 'RUN START', 'PLAN ', 'START ',
                    'SA SETTINGS ', 'PHASE ', 'FINAL BUILD verified=', 'DONE ', 'ERROR ', 'INTERRUPTED ',
                    'ANALYSIS FAIL', 'COMPILE FAIL', 'COMPILE TIMEOUT', 'COMPILE ERROR'))
                    or (' | ' in message.partition('\n')[0] and '; phase_elapsed=' in message.partition('\n')[0])):
                summary = line
                if len(line) > 8192:
                    summary = line[:4096] + '\n[...full text in run log...]\n' + line[-4096:]
                self.link_report.write(summary)
                self.link_report.flush()
            if self.live and message.startswith(('RUN DIRECTORY ', 'COMPILE FAIL','COMPILE TIMEOUT','COMPILE ERROR','ANALYSIS FAIL','AUDIT FALSE_REJECTION')):
                self._clear_line()
                self._console(line)
                if not self.finished:self._render(force=True)
            elif self.live and not message.startswith(('SUMMARY','DONE','ERROR')):
                if not self.finished:self._render()
            else:
                if self.live:self.finish_display()
                self._console(line)

    def _console(self, text):
        # Windows consoles may not represent every character in a path.
        encoding = getattr(sys.stderr, 'encoding', None) or 'utf-8'
        sys.stderr.write(text.encode(encoding, errors='backslashreplace').decode(encoding))
        sys.stderr.flush()

    def _operation(self):
        if self.kind == 'link-scan':
            if 'trial=' in self.detail:
                return 'Testing split for duplicate symbols'
            if self.detail.startswith('baseline'):
                return 'Checking original files for duplicates'
            return 'Scanning external symbols'
        return {
            'initial': 'Compiling initial groups', 'split': 'Compiling split ranges',
            'cleanup': 'Checking adjacent merges', 'search': 'Annealing',
            'verify': 'Waiting for candidate compiles', 'analysis': 'Analyzing sources',
            'index': 'Building checker index', 'audit': 'Checking rejected groups',
            'repair-compile': 'Compiling repaired groups', 'lib-build': 'Rebuilding library project',
            'consumer-link': 'Rebuilding consumer project', 'startup': 'Reading configuration',
            'bisect': 'Checking bisect ranges', 'greedy': 'Checking greedy ranges',
        }.get(self.kind, self.stage)

    def _render(self, force=False):
        now=time.monotonic()
        if not force and now-self.last_render<.1:return
        self.last_render=now
        try:width=max(1,(os.get_terminal_size(sys.stderr.fileno()).columns or 80)-1)
        except (OSError,ValueError,AttributeError):width=79
        groups=(f" cur={self.search['current_groups']} best={self.search['best_groups']}"
                if self.search else '')
        if self.kind in {'greedy','bisect','split','cleanup'} and self.search and 'greedy_groups' in self.search:
            groups=f" groups={self.search['greedy_groups']}"
        bar,detail=self._bar(now)
        if self.kind=='cleanup':
            bar=bar.split(']')[0]+']'
            if self.search and 'greedy_groups' in self.search:groups=f" g={self.search['greedy_groups']}"
        text=(f'{now-self.started:.0f}s {self._operation()} {bar}{detail}{groups} '
              f'run={len(self.active)}/{self.workers} fail={self.failed}')
        if self.search and self.kind not in {'greedy','bisect','split','cleanup'}:text+=f" n={self.search['attempted']}"
        if self.kind in {'context', 'link-scan', 'repair-compile', 'lib-build', 'consumer-link'}:
            text = f'{now-self.started:.0f}s {self._operation()} last_change={now-self.last_activity:.0f}s {self.detail}'
            if self.kind == 'repair-compile':
                text += f' run={len(self.active)}/{self.workers}'
        if self.kind in {'lib-build', 'consumer-link'}:
            text = (f'{self._build_parallelism()} {self._build_status()} '
                    f'quiet={now-self.last_activity:.0f}s {self.detail}')
        # ASCII status ensures byte/character widths agree even in legacy Windows consoles.
        text=(self.step_prefix + text).encode('ascii',errors='backslashreplace').decode()
        self.line_width=width
        self._console('\r'+text[:width].ljust(width))

    def set_plan(self, steps):
        with self.lock:
            self.steps = steps
            self.write('PLAN ' + ' -> '.join(steps))
            self.enter_step(steps[0])

    def enter_step(self, label):
        with self.lock:
            position = self.steps.index(label) + 1
            prefix = f'[step {position}/{len(self.steps)}] '
            if position != self.step_number:
                for index in range(self.step_number, position - 1):
                    self.write(f'SKIPPED step {index + 1}/{len(self.steps)} {self.steps[index]}')
                self.step_number = position
                self.step_prefix = prefix
                self.phase(label)

    def set_totals(self, initial, analysis):
        with self.lock:
            self.initial_total=initial
            self.analysis_total=analysis

    def analysis_completed(self, count):
        with self.lock:
            if self.analysis_done != count:
                self._activity()
            self.analysis_done=count

    def _bar(self, now):
        fraction=None;detail=''
        if self.kind=='initial' and self.initial_total:
            fraction=self.completed/self.initial_total
            detail=f' {self.completed}/{self.initial_total}'
        elif self.kind=='analysis' and self.analysis_total:
            fraction=self.analysis_done/self.analysis_total
            detail=f' {self.analysis_done}/{self.analysis_total}'
        elif self.kind=='search' and self.search and 'search_limit_seconds' in self.search:
            elapsed=self.search['search_elapsed_seconds']+max(0,now-self.search_updated)
            fraction=max(self.search['attempted']/self.search['iteration_limit'],
                         elapsed/self.search['search_limit_seconds'])
        elif self.kind in {'greedy','bisect','split'} and self.search and 'greedy_total' in self.search:
            fraction=self.search['greedy_done']/self.search['greedy_total']
            detail=f" files={self.search['greedy_done']}/{self.search['greedy_total']}"
        elif self.kind=='cleanup' and self.search and 'cleanup_total' in self.search:
            done=self.search['cleanup_done'];total=self.search['cleanup_total']
            fraction=done/total if total else 1
            merged=self.search['cleanup_merges']+self.search.get('cleanup_pass_merges',0)
            detail=(f" r={self.search['cleanup_round']}.{self.search['cleanup_pass']}"
                    f" pairs={done}/{total} merged={merged}")
        if fraction is None:
            # Unknown remaining work (index construction / final verification).
            position=int((now-self.started)*5)%10
            return '['+' '*position+'>'+ ' '*(9-position)+'] --%',detail
        fraction=max(0,min(1,fraction));filled=int(fraction*10)
        return '['+'#'*filled+'-'*(10-filled)+f'] {int(fraction*100):3d}%',detail

    def finish_display(self):
        with self.lock:
            if self.live and not self.finished:
                self._clear_line()
            self.finished=True

    def _clear_line(self):
        self._console('\r'+' '*self.line_width+'\r')

    def _activity(self):
        self.last_activity = time.monotonic()
        self.observations += 1

    def _build_parallelism(self):
        count = self.build_count if self.build_count is not None else '?'
        return f'cl={count}/{self.workers}'

    def _build_status(self):
        strategy = self.link_strategy
        role = 'consumer' if self.kind == 'consumer-link' else 'library'
        total = '?' if self.build_inputs is None else len(self.build_inputs)
        return (f'{role}/{self.build_part} seen={len(self.build_seen)}/{total} '
                f'try={self.build_attempt} {strategy} build={self.build_round}')

    def watch_build_log(self, path, pid=None, attempt=1):
        with self.lock:
            if self.kind == 'lib-build':
                self.build_round += 1
            self.build_attempt = attempt
            self.build_fragment = b""
            self.truncated_build_line = False
            self.build_pid = pid
            self.build_log = path
            self.build_bytes = 0
            self.detail = "waiting for MSBuild output"
            self.write(f"MSBUILD LOG {path}")

    def _observe_build_log(self):
        # MSVC prints source names as it starts them. Count distinct inputs,
        # never command lines or diagnostics that also mention source paths.
        if self.build_inputs is None:
            try:
                paths = self.build_log.with_suffix(".inputs").read_text(encoding="utf-8-sig").splitlines()
            except (OSError, UnicodeError):
                paths = None
            if paths is not None:
                self.build_inputs = {str(PureWindowsPath(p)).casefold() for p in paths if p}
                self.build_names = {}
                for path in self.build_inputs:
                    name = PureWindowsPath(path).name
                    self.build_names[name] = path if name not in self.build_names else None
                self.build_part = "compile"
                self._activity()
        if self.build_log.with_suffix(".linking").is_file():
            operation = "link" if self.kind == "consumer-link" else "archive"
            if self.build_part != operation:
                self.build_part = operation
                self._activity()
        try:
            with self.build_log.open("rb") as stream:
                stream.seek(self.build_bytes)
                chunk = stream.read(1024 * 1024)
        except OSError:
            return
        if not chunk:
            return
        self.build_bytes += len(chunk)
        lines = (self.build_fragment + chunk).split(b"\n")
        self.build_fragment = lines.pop()
        if self.truncated_build_line and lines:
            lines.pop(0)
            self.truncated_build_line = False
        if len(self.build_fragment) > 65536:
            # A huge linker command may arrive without its terminating newline.
            # Never count its suffix as a separately announced source.
            self.build_fragment = b""
            self.truncated_build_line = True
        latest = ""
        for raw in lines:
            line = raw.decode("utf-8-sig", errors="replace").strip()
            if line:
                latest = line
            if self.build_inputs and line.casefold().endswith((".cpp", ".cxx", ".cc", ".c", ".c++")):
                key = line.casefold().replace("/", chr(92))
                path = key if key in self.build_inputs else self.build_names.get(key)
                if path:
                    self.build_seen.add(path)
        self.task_detail(f"log_bytes={self.build_bytes} {latest[:240]}")

    def task_detail(self, detail):
        # Heartbeat renders and logs the latest item even during a long scan.
        with self.lock:
            if detail != self.detail:
                self._activity()
                self.detail = detail

    def phase(self, message):
        with self.lock:
            self.phase_started = self.last_activity = time.monotonic()
            self.observations = self.logged_observations = 0
            self.phase_completed = self.completed
            self.build_log = None
            self.build_pid = self.build_count = None
            self.build_inputs = None
            self.build_seen.clear()
            self.build_part = "setup"
            self.stage = message
            self.detail = message.partition(": ")[2]
            for prefix,kind in [('Clang','analysis'),('initial verification:','initial'),
                                ('annealing:','search'),('waiting for candidate','verify'),
                                ('rejection audit:','audit'),
                                ('greedy initialization:','greedy'),
                                ('bisect initialization:','bisect'),('split initialization:','split'),
                                ('split cleanup:','cleanup'),
                                ('screening cross-jumbo','link-scan'),('link repair scan:', 'link-scan'),
                                ('Preparing standalone macro','context'),
                                ('checking repaired partition','repair-compile'),
                                ('final build: project','lib-build'),('final build: consumer','consumer-link'),
                                ('building checker','index')]:
                if message.startswith(prefix):self.kind=kind;break
            else:self.kind='other'
            self.write('PHASE ' + message)
            if self.live and not self.finished:self._render(force=True)

    def event(self, event):
        with self.lock:
            sources = tuple(event['sources'])
            self._activity()
            if event['event'] == 'compile_start':
                self.active[sources] = time.monotonic()
                self.write('COMPILE START'+(' ['+event['purpose']+']' if event.get('purpose') else '')+'\n  ' + '\n  '.join(sources))
            else:
                self.active.pop(sources, None)
                self.completed += 1
                self.failed += event['status'] != 'pass'
                codes = compile_codes(event['diagnostics'], len(sources)) if event['status'] == 'fail' else []
                labels = ''.join(f' [{code}]' for code in codes)
                self.write(f"COMPILE {event['status'].upper()} ({event['seconds']:.2f}s){labels}"
                           +(' ['+event['purpose']+']' if event.get('purpose') else '')+'\n  '
                           + '\n  '.join(sources)
                           + ('\n' + event['diagnostics'].rstrip() if event['diagnostics'] else ''))

    def _report_silence(self, now):
        if not self.link_report or now - self.last_activity < 60 or self.stall_sample_at == self.last_activity:
            return
        self.stall_sample_at = self.last_activity
        frame = sys._current_frames().get(self.caller_thread)
        stack = []
        while frame and len(stack) < 10:
            stack.append(f'{Path(frame.f_code.co_filename).name}:{frame.f_lineno}:{frame.f_code.co_name}')
            frame = frame.f_back
        self.write(f'LINK WAIT stage={self.stage} quiet={now-self.last_activity:.0f}s '
                   f'msbuild_pid={self.build_pid} caller={" <- ".join(stack)}')

    def _heartbeat(self):
        next_sample = 0.0
        next_log=time.monotonic()+self.interval
        while not self.stop.wait(min(.2,self.interval)):
            with self.lock:
                now=time.monotonic()
                if self.build_log is not None and now >= next_sample:
                    if self.build_pid:
                        self.build_count = compiler_count(self.build_pid)
                    self._observe_build_log()
                    next_sample = now + min(1, self.interval)
                if self.live and not self.finished:self._render()
                if now<next_log:continue
                next_log=now+self.interval
                now = time.monotonic()
                self._report_silence(now)
                updates = self.observations - self.logged_observations
                self.logged_observations = self.observations
                activity = (f'phase_elapsed={now-self.phase_started:.1f}s; updates=+{updates}; '
                            f'last_change={now-self.last_activity:.1f}s ago')
                detail = ''.join(f'\n  running {time.monotonic()-start:.1f}s: ' + ', '.join(paths)
                                 for paths, start in self.active.items())
                search = (f"; initial={self.search['initial_groups']}, current(provisional)={self.search['current_groups']}, "
                          f"best(verified)={self.search['best_groups']}, neighbors={self.search['attempted']}, "
                          f"accepted={self.search['accepted']}, temperature={self.search['temperature']:.6g}"
                          if self.search else '')
                if self.kind in {'greedy','bisect','split'} and self.search and 'greedy_groups' in self.search:
                    search=(f"; files={self.search['greedy_done']}/{self.search['greedy_total']}, "
                            f"formed_groups={self.search['greedy_groups']}")
                if self.kind=='cleanup' and self.search and 'cleanup_total' in self.search:
                    search=(f"; round={self.search['cleanup_round']}, pass={self.search['cleanup_pass']}, "
                            f"pairs={self.search['cleanup_done']}/{self.search['cleanup_total']}, "
                            f"merged={self.search['cleanup_merges']+self.search.get('cleanup_pass_merges',0)}, "
                            f"groups={self.search['greedy_groups']}")
                if self.kind in {'context', 'link-scan', 'lib-build', 'consumer-link', 'repair-compile'}:
                    detail = self.detail
                    if self.kind in {'lib-build', 'consumer-link'}:
                        detail = f'{self._build_parallelism()} {self._build_status()} {detail}'
                    if self.kind == 'repair-compile':
                        detail += f'; completed={self.completed-self.phase_completed}; active={len(self.active)}/{self.workers}'
                    if self.kind == 'repair-compile':
                        detail += ''.join(f'\n  running {now-start:.1f}s: ' + ', '.join(paths)
                                          for paths, start in self.active.items())
                    self.write(f'{self._operation()} | {self.stage}; {activity}; {detail}')
                    continue
                self.write(f'{self._operation()} | {self.stage}{search}; {activity}; compile completed={self.completed}, '
                           f'failed={self.failed}, active={len(self.active)}/{self.workers}' + detail)

    def update_search(self, snapshot):
        with self.lock:
            metrics = ('attempted', 'greedy_done', 'cleanup_done', 'cleanup_round', 'cleanup_pass')
            if not self.search or any(snapshot.get(k) != self.search.get(k) for k in metrics):
                self._activity()
            self.search = dict(snapshot)
            self.search_updated=time.monotonic()
            if self.live and not self.finished:self._render()

    def summary(self, result):
        s=result['stats']; settings=result['settings']
        passed=sum(c['status']=='pass' for c in result['checks'])
        initial=result['initial_group_count'];final=result['best_group_count']
        initial_calls=result['initial_compile_calls']
        if result.get('stop_reason')=='final_build_failed':
            group_line=f"  Final build failed after compile verification of {len(result['search_best_groups'])} groups"
        else:
            group_line=(f'  Groups: initial={initial} -> final(verified)={final}; reduction={initial-final} ({100*(initial-final)/initial:.1f}%)'
                    if result['verified'] else
                    f"  INCOMPLETE: verified_groups={len(result['partial_groups'])}, unchecked_groups={len(result['unverified_groups'])}, failed_groups={len(result['failed_groups'])}; no verified partition")
        if result['stop_reason'].startswith('link_risk_'):
            group_line = '  No partition exported: ' + result['stop_reason']
        self.write('\n'.join([
            'SUMMARY',
            group_line,
            f"  Initial checks: {'performed' if result['initial_check_performed'] else 'skipped'}; annealing_executed={result['annealing_executed']}",
            f"  Initialization: {settings['initializer']}; annealing={'on' if settings['anneal'] else 'off'}; after_initialization={result['anneal_initial_group_count']} groups",
            f"  Annealing: seed={result['seed']}, iterations_limit={settings['iterations']}, search_limit={settings['seconds']:g}s",
            f"  Temperature: {settings['start_temperature']:g} -> {settings['end_temperature']:g}; exponential cooling (iteration/time progress)",
            f"  Limits: compile_timeout={result['configuration']['timeout_seconds']:g}s, compile_workers={settings['workers']}, analysis_workers={result['configuration']['analysis_jobs']}; compile count is unlimited",
            '  Neighbor probabilities: move/swap/merge/split/reorder=20% each (before feasibility checks)',
            f"  Neighbors: attempted={s['attempted']}, accepted={s['accepted']}, improving={s['accepted']-s['accepted_equal']-s['accepted_worse']}, equal={s['accepted_equal']}, worse={s['accepted_worse']}",
            '  Neighbor attempts by operation: '+', '.join(f'{k}={v}' for k,v in s['operations'].items()),
            f"  Rejections: fast={s['fast_rejected']}, known_compile_failure={s['known_failure_rejected']}, temperature={s['temperature_rejected']}, no_op={s['no_op']}",
            f"  Compiles: total={result['compile_calls']}, initial={initial_calls}, candidates={result['compile_calls']-initial_calls}, pass={passed}, fail={result['compile_calls']-passed}, peak_parallel={result['peak_active_compiles']}",
            f"  Checks: checker={result['configuration']['checker']}, quick_calls={s['quick_calls']}, best_candidate_offers={s['offers']}, verified_best_updates={len(result['trajectory'])-1}, false_passes={result['false_pass_count']}, analysis_cache_hits={result['cache_hits']}",
            f"  Wall time: preparation={result['preparation_seconds']:.2f}s, index={result['index_seconds']:.2f}s, initial_compile={result['baseline_seconds']:.2f}s, initialization={result['initialization_seconds']:.2f}s, search={result['search_seconds']:.2f}s, final_wait={result['drain_seconds']:.2f}s, run={result['run_seconds']:.2f}s",
            f"  Cumulative worker time (overlaps in parallel): analysis={result['preparation_worker_seconds']:.2f}s (includes cached profiles), compile={result['compile_seconds']:.2f}s; quick_check={result['quick_seconds']:.2f}s",
            f"  Stop reason: {result['stop_reason']}; verified={result['verified']}",
            f'  Full log: {self.log_path}',
        ]))
        if result.get('initialization'):
            g=result['initialization']
            self.write(f"SUMMARY {settings['initializer']}: files={g['processed_sources']}/{g['total_sources']}, formed_groups={g['formed_groups']}, "
                       f"merged={g['merged']}, attempts={g['attempted']}, fast_rejected={g['fast_rejected']}, "
                       f"compile_calls={g['compile_calls']}, peak_parallel={g['peak_active_compiles']}, "
                       f"discarded_lookahead={g.get('discarded_candidates',0)}, cleanup_merges={g.get('cleanup_merges',0)}, "
                       f"cleanup_rounds={g.get('cleanup_round',0)}, cleanup_checked={g.get('cleanup_checked',0)}, stop={g['stop_reason']}")
        if 'rejection_audit' in result:
            audit=result['rejection_audit']
            self.write(f"SUMMARY audit: extra_compiles={audit['compile_calls']}, false_rejections={audit['false_rejection']}, "
                       f"confirmed_rejections={audit['confirmed_rejection']}, inconclusive={audit['inconclusive']}, "
                       f"wall={audit['seconds']:.2f}s; log={audit['log_file']}")

    def close(self):
        self.stop.set()
        self.thread.join()
        self.finish_display()
        self.output.close()
        if self.link_report:
            self.link_report.close()
