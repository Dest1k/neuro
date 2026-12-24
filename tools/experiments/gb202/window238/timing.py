# SPDX-License-Identifier: MIT
"""Compile one operation's schedule into copies of the pinned guest witnesses."""
from dataclasses import dataclass, fields
from hashlib import sha256

NS = 10**9
JOBS = {
    "345067cbcee961ba4a312c7bad49b103a9ac98318a7525acc68895eb847174ad": "A",
    "6f0e2f8777db978b0100482d7cb852ebfc3be0231e2e2cbfc366771c71a5c93f": "B",
}
PINS = {
    "release/phases.py": "78d1261449517a93a0f6473442a2b4ee18518ead6080461d55928f5621fa5bc0",
    "release/control_witness.py": "d6b79a1432c4805722868c4d1dffebdd8a81de46ba71ca24b4ae9277e77736f6",
    "release/gateway_witness3.py": "b561d78987e7b72d69f6ec291c8a2da8c44f5a1d82a50d92595a0345d14199f3",
}


@dataclass(frozen=True, kw_only=True)
class Timing:
    """All durations in seconds. Prepare with admission open.

    Stage offsets are BOOTTIME relative to the guest budget record. The
    original guest permits four seconds between budget and admission cut.
    The recovery timer can fire 1.25 s later than the nominal alarm.
    """
    prepare_s: int
    drain_s: int
    switch_s: int
    load_s: int
    compile_s: int
    warmup_s: int
    trial_s: int
    rollback_s: int
    stock_s: int
    verify_s: int

    def __post_init__(self):
        if any(type(v) is not int or v < 0 for v in
               (getattr(self, f.name) for f in fields(self))):
            raise ValueError("whole nonnegative seconds required")
        if (self.prepare_s <= 16 or self.drain_s <= 10 or
                min(self.trial_s, self.rollback_s, self.stock_s, self.verify_s) <= 0):
            raise ValueError("insufficient preparation, mapping, trial or recovery time")
        if self.lease_s * NS >= 10**19:
            raise ValueError("lease outside gateway wire format")

    @property
    def stages(self):
        # Keep the existing guard intervals for the common stop, worker exit,
        # timer arm, direct route expiry, stock release and observer flush.
        stop = self.drain_s + 4 + 9
        cool = stop + 8
        spend = cool + self.switch_s + self.load_s + self.compile_s + self.warmup_s
        client = spend + 2 + self.trial_s
        alarm = client + 20
        released = alarm + self.rollback_s + 14
        stock = released + 35 + self.stock_s
        return dict(armed=1, ready=4, mapping=10, drain=self.drain_s,
                    stop=stop, held=stop + 5, cool=cool, spend=spend,
                    exchange=spend + 2, client=client, delivered=client + 1,
                    commit=client + 4, done=client + 7, alarm=alarm,
                    released=released, unhold=released + 35, stock=stock,
                    report=stock + self.verify_s)

    @property
    def alarm_s(self):
        return self.stages["alarm"]

    @property
    def lease_s(self):
        # Even with floor-to-second rounding and the direct route ending
        # three seconds early, retain the requested rollback interval.
        return self.total_s

    @property
    def report_s(self):
        return self.stages["report"]

    @property
    def observe_s(self):
        return self.report_s + 25

    @property
    def total_s(self):
        return self.observe_s + 10

    @property
    def calendar_s(self):
        return self.total_s + 10

    @property
    def issue_s(self):
        return self.prepare_s + self.total_s

    @property
    def timeout_s(self):
        return self.total_s + 25

    @property
    def reserve_ns(self):
        # The 1.25 s systemd arm/accuracy allowance belongs to the alarm.
        return (self.total_s - self.alarm_s) * NS - 1_250_000_000

    def plan(self, *, operation, generation, cut_ns):
        from window_budget import WindowPlan
        return WindowPlan(operation=operation, generation=generation, start_ns=cut_ns,
                          deadline_ns=cut_ns + self.total_s * NS, reserve_ns=self.reserve_ns,
                          drain_ns=self.drain_s * NS, lease_end_ns=cut_ns + self.lease_s * NS)


def _replace(source, old, new):
    if source.count(old) != 1:
        raise ValueError("unexpected guest template")
    return source.replace(old, new, 1)


def _job(src, t):
    kind = JOBS.get(sha256(src.encode()).hexdigest())
    if not kind:
        raise ValueError("unknown job")
    stages = t.stages
    if kind == "B" and stages["commit"] - stages["cool"] <= 90:
        raise ValueError("insufficient budget for existing B worker")
    start = src.index("MARK58=125\n")
    end = src.index("def epoch58():", start)
    # RuntimeMaxSec is relative to each service's own start. Keep apply
    # and its stop timeout strictly before rescue. Verification runs in
    # parallel and outlives the report. Never lengthen worker safety TTLs.
    schedule = (
        f"MARK58={t.lease_s}\nEARLY58={stages!r}\n"
        f"APPLY58,STOP58,ALARM58,RESCUE58,VERIFY58={t.alarm_s-7},3,"
        f"EARLY58['alarm'],{stages['stock']-t.alarm_s},{t.report_s+20}\n"
    )
    src = src[:start] + schedule + src[end:]
    for old, new in (
        ("(now+310)*10**6", f"(now+{t.calendar_s})*10**6"),
        ("stamp<=now+310000000", f"stamp<=now+{t.calendar_s * 10**6}"),
        ("margin_us=stamp-now-310000000", f"margin_us=stamp-now-{t.calendar_s * 10**6}"),
        ("ttl_ms=125000", f"ttl_ms={t.lease_s * 1000}"),
        ("1 <= ttl_ms <= 125000", f"1 <= ttl_ms <= {t.lease_s * 1000}"),
        ("57000<=ms<=122000",
         "0<ms<=(MARK58-3)*1000 and ms*1000000>=left58(ALARM58)+4750000000"),
        ("limit-start<=125*NANO55", "limit-start<=MARK58*NANO55"),
        ("re.fullmatch('[1-9][0-9]{0,2}',delay)",
         "len(delay)<=len(str(MARK58)) and re.fullmatch('[1-9][0-9]*',delay)"),
        ("int(delay)<=upper<=125", "int(delay)<=upper<=MARK58"),
        ("if not p.poll(max(0,(left58(deadline)+999999)//1000000)):break",
         "if not p.poll(min(2147483647,max(0,(left58(deadline)+999999)//1000000))):continue"),
        # The guest checks ready to launch-bound in steps.inc (<6 s).
        # Recheck at cut after systemd dispatch, verifier startup and preflight.
        ("        cut=bt()",
         "        dispatched238=readrec('launch-bound')['t'][1]\n"
         "        cut=bt()\n"
         "        assert type(dispatched238) is int and 0<cut-dispatched238<10*NS"),
    ):
        src = _replace(src, old, new)
    return src


def adapt(files, timing):
    """Return texts only. Expired identities and deployment pins remain inert."""
    if type(timing) is not Timing:
        raise ValueError("explicit operation schedule required")
    out = dict(files)
    job = "release/job.py"
    if not all(type(out.get(name)) is str for name in (*PINS, job)):
        raise ValueError("missing guest files")
    out[job] = _job(out[job], timing)
    for name, pin in PINS.items():
        src = out[name]
        if sha256(src.encode()).hexdigest() != pin:
            raise ValueError("unexpected source " + name)
        if name.endswith("/phases.py"):
            src = _replace(src, "55_000_000_000", str(timing.drain_s * NS))
        old = "300 * 10**9" if name.endswith("/gateway_witness3.py") else "125_000_000_000"
        out[name] = _replace(src, old, str(timing.lease_s * NS))
    for name in (*PINS, job):
        compile(out[name], name, "exec", dont_inherit=True)
    return out
