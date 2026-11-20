"""Shared annealing neighborhood and verification exception."""


class VerificationError(RuntimeError):
    pass


def neighbor(state, rng):
    groups=[list(group) for group in state]
    operation=rng.choice(['move','swap','merge','split','reorder'])
    if operation=='merge' and len(groups)>1:
        a,b=rng.sample(range(len(groups)),2)
        groups[a].extend(groups[b]);del groups[b]
    elif operation=='split':
        options=[i for i,g in enumerate(groups) if len(g)>1]
        if not options:return None,operation
        a=rng.choice(options);cut=rng.randrange(1,len(groups[a]))
        groups.append(groups[a][cut:]);groups[a]=groups[a][:cut]
    elif operation=='move' and len(groups)>1:
        a,b=rng.sample(range(len(groups)),2)
        item=groups[a].pop(rng.randrange(len(groups[a])))
        groups[b].insert(rng.randrange(len(groups[b])+1),item)
        if not groups[a]:del groups[a]
    elif operation=='swap' and len(groups)>1:
        a,b=rng.sample(range(len(groups)),2)
        i,j=rng.randrange(len(groups[a])),rng.randrange(len(groups[b]))
        groups[a][i],groups[b][j]=groups[b][j],groups[a][i]
    elif operation=='reorder':
        options=[i for i,g in enumerate(groups) if len(g)>1]
        if not options:return None,operation
        a=rng.choice(options);i,j=rng.sample(range(len(groups[a])),2)
        item=groups[a].pop(i);groups[a].insert(j,item)
    else:return None,operation
    result=tuple(tuple(g) for g in groups)
    return (None if result==state else result),operation
