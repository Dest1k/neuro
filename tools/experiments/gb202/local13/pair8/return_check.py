"""Post-open check for a dedicated Linux recovery process. No control actions."""


def verify_reopened(n, start, env):
    import re
    import signal

    ns = 1_000_000_000
    clock, record = env["clock"], env["record"]
    opened = last = clock()
    if not (__debug__ and re.fullmatch("bc55-[a-f0-9]{24}", n)
            and type(start) is type(opened) is int and 0 <= start <= opened):
        raise ValueError("invalid recovery scope")
    end = min(start + 285*ns, opened + 175*ns)
    latest = end - 45*ns  # 35 s for measure58 plus 10 s for final checks.

    def now(limit=end):
        nonlocal last
        t = clock()
        if type(t) is not int or t < last:
            raise RuntimeError("recovery clock discontinuity")
        if t >= limit:
            raise TimeoutError("recovery budget")
        last = t
        return t

    def ready(limit):
        while True:
            now(limit)
            stock = env["stock"]()
            at = now(limit)
            if stock is True:
                return at
            if stock is not False:
                raise RuntimeError("unknown stock state")
            env["sleep"](min(.65, (limit-at)/ns))
            if now(limit) == at:
                raise RuntimeError("stalled recovery clock")

    class Expired(BaseException):
        pass

    def expire(*_):
        raise Expired

    if any(signal.getitimer(signal.ITIMER_REAL)):
        raise RuntimeError("occupied recovery timer")
    old = signal.signal(signal.SIGALRM, expire)
    try:
        signal.setitimer(signal.ITIMER_REAL, (end-now(latest))/ns)
        record("return-check", dict(issue=n, opened=opened, end=end, ok=False))
        record("return-smoke-intent", dict(issue=n, at=ready(latest)))
        now(latest)  # Durable single-use intent, including any time spent syncing it.
        row = env["measure"]()
        now()
        verdict = env["verify"](row)
        if verdict is not None and verdict is not True:
            raise RuntimeError("smoke failed")
        record("return-smoke-ok", dict(issue=n, at=now()))
        at = ready(end)
        result = dict(ok=True, at=at, opened=opened, elapsed_ns=at-start, stock=True, smoke=True)
        record("verified", result)
        now()
        return result
    except (Expired, TimeoutError) as exc:
        signal.setitimer(signal.ITIMER_REAL, 0)
        record("return-unconfirmed", dict(issue=n, opened=opened, end=end, ok=False))
        raise TimeoutError("return unconfirmed") from exc
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)
