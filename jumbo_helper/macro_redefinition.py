"""Replay direct source macro definitions without launching a preprocessor."""
from functools import lru_cache
from pathlib import Path
import re


# Protect quoted strings when removing comments, including strings containing URLs.
_LEX = re.compile(r"""//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'""")
_TOKEN = re.compile(r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\w+|[^\s]""")
_DIRECTIVE = re.compile(r'^\s*#\s*(\w+)\b(.*)$')
_NAME = re.compile(r'\s+([A-Za-z_]\w*)(.*)$')


def macro_errors_enabled(command):
    """Recognize explicit warning options; unknown wrapper policies stay off."""
    general = False
    specific = None
    for arg in command:
        if arg in ('-w', '/w', '/W0', '-Wno-macro-redefined', '/wd4005'):
            return False
        if arg in ('/WX', '-Werror', '-WX'):
            general = True
        elif arg in ('/WX-', '-Wno-error', '-WX-'):
            general = False
        elif arg in ('/we4005', '-Werror=macro-redefined'):
            specific = True
        elif arg == '-Wno-error=macro-redefined':
            specific = False
    return general if specific is None else specific


def directive_events(text, *, context=False):
    text = text.replace('\\\r\n', '').replace('\\\n', '')
    # Excluded lexer features can hide or introduce entire directives.
    if 'R"' in text or '%:' in text or '??' in text or '_Pragma' in text or '__pragma' in text:
        return [('stop', '', None)]
    text = _LEX.sub(lambda m: ' ' + '\n' * m[0].count('\n')
                    if m[0].startswith('/') else m[0], text)
    events = []
    depth = 0
    for line in text.splitlines():
        directive = _DIRECTIVE.match(line)
        if not directive:
            continue
        kind, tail = directive.groups()
        if kind in ('if', 'ifdef', 'ifndef'):
            depth += 1
        elif kind == 'endif':
            depth -= 1
        elif kind in ('include', 'include_next', 'import'):
            # An uninspected header may undefine names.
            events.append(('clear', '', None))
        elif context and kind == 'pragma' and re.match(r'\s*pack\b', tail):
            size = re.fullmatch(r'\s*pack\s*\(\s*(1|2|4|8|16)?\s*\)\s*', tail)
            events.append(('pack', '', size[1] if size and not depth else None))
        elif kind == 'pragma' and any(word in tail for word in ('diagnostic', 'warning', 'system_header')):
            events.append(('stop', '', None))
        elif kind == 'pragma' and any(word in tail for word in ('push_macro', 'pop_macro')):
            events.append(('clear', '', None))
        elif kind in ('define', 'undef'):
            match = _NAME.fullmatch(tail)
            if not match:
                continue
            name, body = match.groups()
            if depth or kind == 'undef':
                events.append(('forget', name, None))
            else:
                # Distinguish function-like F(x) from object-like F (x).
                if context:
                    params = ''
                    if body.startswith('('):
                        function = re.match(r'\((?:[\w\s,.]*)\)', body)
                        if not function:
                            events.append(('forget', name, None))
                            continue
                        params, body = function[0], body[function.end():]
                    events.append(('define', name, name + params + '=' + body.strip()))
                    continue
                signature = (body.startswith('('), tuple(_TOKEN.findall(body)))
                events.append(('define', name, signature))
    return events


class MacroRedefinitions:
    def __init__(self, texts=None):
        @lru_cache(maxsize=None)
        def events(path):
            source = texts[path] if texts is not None else Path(path).read_text(
                encoding='utf-8-sig', errors='surrogateescape')
            return directive_events(source)
        self.events = events

    def conflict(self, paths):
        defined = {}
        for source in paths:
            for action, name, signature in self.events(source):
                if action == 'stop':
                    return None
                if action == 'clear':
                    defined.clear()
                elif action == 'forget':
                    defined.pop(name, None)
                else:
                    previous = defined.get(name)
                    if previous and previous[0] != source and previous[1] != signature:
                        return f'JBH-C101: {name} redefined in {source} after {previous[0]}'
                    defined[name] = (source, signature)
        return None
