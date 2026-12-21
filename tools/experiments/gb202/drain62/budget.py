"""Bounded timeout and recovery-result helpers for isolated DRAIN62 checks."""

NS = 1_000_000_000


def remaining_timeout(deadline, now, configured):
    if type(deadline) is not int or type(now) is not int or type(configured) is not int:
        raise TypeError("nanoseconds required")
    if configured <= 0:
        raise ValueError("invalid configured timeout")
    remaining = deadline - now
    if remaining <= 0:
        raise TimeoutError("deadline")
    return min(remaining, configured)


def run_with_deadline(deadline, clock, operation, configured):
    timeout = remaining_timeout(deadline, clock(), configured)
    result = operation(timeout)
    if clock() >= deadline:
        raise TimeoutError("deadline")
    return result


def recovery_result(*, opened, response, resources, done, gpu_issued,
                    t_checked=False, c_checked=False):
    """Report observed access, verified return and same-operation evidence separately."""
    if any(type(x) is not bool for x in
           (opened, response, resources, done, gpu_issued, t_checked, c_checked)):
        raise TypeError("explicit evidence flags required")
    return {
        "access_open": opened,
        "verified": opened and response and resources and done,
        "gpu_result": gpu_issued and t_checked and c_checked,
    }


def require_stable_unknown(before, after):
    if before != after:
        raise RuntimeError("new unknown requires reconciliation")
