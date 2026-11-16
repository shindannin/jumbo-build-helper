"""Parse Clang's Make dependency list without treating Windows paths as shell code."""
import re


def parse_dependencies(text):
    text = re.sub(r'\\\r?\n', '', text)
    target, separator, body = text.partition(':')
    if not separator or target.strip() != 'jbh':
        raise ValueError('expected the explicit jbh dependency target')
    paths, token = [], []
    i = 0
    while i < len(body):
        char = body[i]
        if char == '\\' and i+1 < len(body) and body[i+1] in ' \t\\#:$':
            token.append(body[i+1]); i += 2; continue
        if char == '$' and i+1 < len(body) and body[i+1] == '$':
            token.append('$'); i += 2; continue
        if char == '#':
            break
        if char.isspace():
            if token: paths.append(''.join(token)); token = []
        else:
            token.append(char)
        i += 1
    if token: paths.append(''.join(token))
    if not paths: raise ValueError('empty dependency list')
    return paths
