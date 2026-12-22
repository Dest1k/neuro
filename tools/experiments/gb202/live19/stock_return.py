"""LIVE19 return evidence. Only the operator can verify the physical inputs.

An observed service return is never a grant. A frozen worker can be under
normal management before it has acquired any compute contexts.
"""


def stock_layout(rows, ranks, pid):
    """Return the number of stock contexts, or None for any other layout."""
    if len(ranks) != 4 or len(set(ranks)) != 4 or pid <= 1 or pid in ranks:
        return None
    tp = [[i, p, i] for i, p in enumerate(ranks)]
    if sorted(rows) == tp:
        return 0
    if sorted(rows) == sorted(tp + [[i, pid, 4] for i in range(4)]):
        return 4
    return None


def stock_state(s, runtime):
    """Classify a coordinator sample. Never infer actual freezing from a label."""
    if (not all(type(s[k]) is list for k in ('active', 'queued', 'unknown'))
            or any(s[k] for k in ('unknown', 'benchmark_hold', 'model_hold',
                                  'miner_resume_hold', 'inhibit', 'gpu_unknown',
                                  'stop_failed', 'miner_error', 'miner_retry_attempt'))
            or not (s['mining_enabled'] is s['power_commissioned'] is s['miner_running'] is True)
            or s['engine_state'] != 'ready' or s['runtime_generation'] != runtime):
        return None
    if s['srb_state'] not in ('running', 'paused'):
        return None
    if s['miner_paused'] is False and s['miner_pause_mode'] is None:
        return 'running' if s['srb_state'] == 'running' else 'unpaused'
    if s['srb_state'] == 'paused' and s['miner_paused'] is True and s['active']:
        if s['miner_pause_mode'] in ('hot', 'freeze'):
            return s['miner_pause_mode']
    return None


def stock_result(state, frozen, contexts):
    """Called only after stable identity, demand and physical checks."""
    if type(frozen) is not int or type(contexts) is not int:
        return None
    if frozen == 1 and contexts in (0, 4) and state in ('running', 'freeze'):
        return 'delegated'
    if frozen == 0 and contexts == 4:
        if state == 'hot':
            return 'hot'
        if state in ('running', 'unpaused'):
            return 'idle'
    return None
