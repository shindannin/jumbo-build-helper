"""Policy for omitting upfront checks without trusting unchecked fallback groups."""


def use_initial_checks(policy, initializer, compiler_only, resumed):
    if policy not in {'auto','on','off'}:raise ValueError('invalid initial-check policy')
    can_skip=initializer=='split' and compiler_only and not resumed
    if policy=='off' and not can_skip:
        raise ValueError('--initial-check off requires split, compiler-only mode and no --resume')
    return policy=='on' or (policy=='auto' and not can_skip)
