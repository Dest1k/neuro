"""Classify a single coordinator snapshot without copying request data.

The result is diagnostic only. Admission still belongs to the existing guard.
"""


def idle_evidence(snapshot, phase, expected=None):
    """Report shape and presence, never list elements, lengths or generation values."""
    if phase not in ('site', 'initial', 'final'):
        raise ValueError('bad phase')
    obj = type(snapshot) is dict
    row = snapshot if obj else {}
    result = {'phase': phase, 'snapshot': 'object' if obj else 'invalid'}
    for field in ('queued', 'active', 'unknown'):
        if field not in row:
            result[field] = 'missing'
        elif type(row[field]) is not list:
            result[field] = 'invalid'
        else:
            result[field] = 'present' if row[field] else 'empty'
    pair = row.get('miner_generation'), row.get('runtime_generation')
    if not all(type(x) is int and x >= 0 for x in pair):
        result['generation'] = 'invalid'
    elif expected is None:
        result['generation'] = 'sampled'
    else:
        result['generation'] = 'same' if pair == expected else 'changed'
    return result


def checked_evidence(row):
    """Allow only the finite diagnostic vocabulary on receipt."""
    if type(row) is not dict:
        raise ValueError('bad evidence')
    allowed = {
        'phase': ('initial', 'final', 'site'),
        'snapshot': ('object', 'invalid'),
        'generation': ('sampled', 'same', 'changed', 'invalid'),
        'queued': ('empty', 'present', 'missing', 'invalid'),
        'active': ('empty', 'present', 'missing', 'invalid'),
        'unknown': ('empty', 'present', 'missing', 'invalid'),
    }
    if row.keys() != allowed.keys() or any(
        type(row[k]) is not str or row[k] not in allowed[k] for k in allowed
    ):
        raise ValueError('bad evidence fields')
    if row['snapshot'] == 'invalid' and (
        row['generation'] != 'invalid'
        or any(row[k] != 'missing' for k in ('queued', 'active', 'unknown'))
    ):
        raise ValueError('bad snapshot evidence')
    if row['generation'] != 'invalid' and (
        (row['phase'] == 'final') != (row['generation'] in ('same', 'changed'))
    ):
        raise ValueError('bad generation evidence')
    return row
