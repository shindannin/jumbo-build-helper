"""Compiler presets and validation; compilation always uses an argv, not a shell."""


def arguments(value, label):
    if not isinstance(value, list) or not value or not all(isinstance(x, str) and x for x in value):
        raise ValueError(label + ' must be a nonempty array of strings')
    return list(value)


def compiler_command(value, kind=None, executable=None, extra=()):
    if isinstance(value, list):
        if kind:
            raise ValueError('--compiler requires a compiler preset object, not a custom argv array')
        command = arguments(value, 'compiler')
        if executable: command[0] = executable
        command.extend(extra)
    else:
        if value is None: value = {}
        if not isinstance(value, dict): raise ValueError('compiler must be a preset object or argv array')
        selected = kind or value.get('kind', 'clang')
        if selected not in {'clang', 'gcc', 'msvc'}: raise ValueError('compiler kind must be clang, gcc, or msvc')
        flags = value.get('flags', [])
        if not isinstance(flags, list) or not all(isinstance(x, str) and x for x in flags):
            raise ValueError('compiler.flags must be an array of strings')
        if kind and kind != value.get('kind', kind) and flags:
            raise ValueError('cannot reuse flags from a different compiler kind; select a matching configuration')
        default = {'clang':'clang++', 'gcc':'g++', 'msvc':'cl.exe'}[selected]
        binary = executable or (value.get('executable', default) if selected==value.get('kind',selected) else default)
        if not isinstance(binary, str) or not binary: raise ValueError('compiler executable must be a string')
        command = [binary, *flags, *extra]
        if selected == 'msvc':
            command += ['/nologo', '/c', '/TP', '{source}', '/Fo{object}', '/Fd{pdb}']
        else:
            command += ['-c', '{source}', '-o', '{object}']
    if not any('{source}' in arg for arg in command):
        raise ValueError('compiler command must contain {source}')
    return command


class CompilerOnlyChecker:
    """No prediction or preparation: submit provisional candidates for real checks."""
    is_approximate = False
    index_seconds = 0.0

    def check_status(self, paths):
        return 'pass'  # eligibility for verification, not a prediction of success
