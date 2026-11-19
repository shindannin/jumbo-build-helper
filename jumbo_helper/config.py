"""Compiler presets and validation; compilation always uses an argv, not a shell."""


def arguments(value, label):
    if not isinstance(value, list) or not value or not all(isinstance(x, str) and x for x in value):
        raise ValueError(label + ' must be a nonempty array of strings')
    return list(value)



def warning_policy(value, kind=None, macro_redefinition=None, warnings_as_errors=None):
    """Resolve requested driver flags; raw argv wrappers must configure themselves."""
    custom=isinstance(value,list)
    options=value if isinstance(value,dict) else {}
    selected=kind or options.get('kind','clang')
    macro=macro_redefinition if macro_redefinition is not None else options.get(
        'macro_redefinition','default' if custom or selected=='gcc' else 'error')
    all_warnings=warnings_as_errors if warnings_as_errors is not None else options.get('warnings_as_errors',False)
    if not isinstance(macro,str) or macro not in {'error','default'}:raise ValueError('macro_redefinition must be error or default')
    if not isinstance(all_warnings,bool):raise ValueError('warnings_as_errors must be boolean')
    if custom and (macro=='error' or all_warnings):
        raise ValueError('warning policy requires a compiler preset; custom argv must specify warning flags explicitly')
    if selected=='gcc' and macro=='error':
        raise ValueError('GCC macro-only error policy is unsupported; use --warnings-as-errors or explicit flags')
    flags=[]
    if macro=='error':flags.append('/we4005' if selected=='msvc' else '-Werror=macro-redefined')
    if all_warnings:flags.append('/WX' if selected=='msvc' else '-Werror')
    return {'macro_redefinition':macro,'warnings_as_errors':all_warnings,
            'management':'external' if custom else 'preset','added_flags':flags}

def compiler_command(value, kind=None, executable=None, extra=(), *,
                     macro_redefinition=None, warnings_as_errors=None):
    policy=warning_policy(value,kind,macro_redefinition,warnings_as_errors)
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
        command = [binary, *flags, *extra, *policy['added_flags']]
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
