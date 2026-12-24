# SPDX-License-Identifier: MIT
"""One-shot observations for the first positive grant after verified delivery."""
from hashlib import sha256

from tools.experiments.gb202.window238.observe252 import _once


W32 = "d19e0c0e75619f7711110edcc98bc037a2aaa780c5bb859d004a1a0edd2ff18b"


def worker(source):
    if sha256(source.encode()).hexdigest() != W32:
        raise ValueError("unexpected worker source")
    # Keep marks outside the report until the frozen HOLD prefix has been
    # checked by extend. Other grants, zero frames and warmup stay unchanged.
    source = _once(source,
        """        action = self.gate.observe(self._idle, raise_on_error=True,
                                   confirmed_idle=self.state == 'resume')""",
        """        first = self.state == 'resume' and self.frames[-1]['duty'] == [0] * len(RANKS)
        if first:
            self.resume265 = dict(begin=clock())
        try:
            action = self.gate.observe(self._idle, raise_on_error=True,
                                       confirmed_idle=self.state == 'resume')
        finally:
            if first:
                self.resume265['end'] = clock()
                self.report['resume265'] = self.resume265""")
    source = _once(source, """            self.report['fresh_begin_ns'] = clock()""",
                   """            self.report['fresh_begin_ns'] = self.resume265['fresh_begin'] = clock()""")
    source = _once(source,
        """            self.report['fresh_end_ns'] = clock()
            self._ready()""",
        """            self.report['fresh_end_ns'] = self.resume265['fresh_end'] = clock()
            self._ready()
            self.resume265['ready'] = clock()""")
    # _idle just called _ready (which runs the complete _check). No worker
    # command or I/O intervenes before _send_frame. Keep the final live check
    # AFTER extend and before the revision, expiry and fanout checks.
    source = _once(source,
        """            self._check()
            if self.frames[-1]['duty'] == [0] * len(RANKS):
                if self.state == 'resume':
                    checkpoint, self.checkpoint = self.checkpoint, None
                    extend(self.root, self.report, begin, checkpoint, self.lib.bench_resident_loopback)""",
        """            first = self.state == 'resume' and self.frames[-1]['duty'] == [0] * len(RANKS)
            if not first:
                self._check()
            if self.frames[-1]['duty'] == [0] * len(RANKS):
                if self.state == 'resume':
                    self.resume265['check1'] = begin
                    checkpoint, self.checkpoint = self.checkpoint, None
                    extend(self.root, self.report, begin, checkpoint, self.lib.bench_resident_loopback)
                    self.resume265['extend'] = clock()""")
    source = _once(source, """            self._check()
            if self.state == 'resume':
                need((epoch,""", """            self._check()
            if first:
                self.resume265['check2'] = clock()
            if self.state == 'resume':
                need((epoch,""")
    source = _once(source, """                deadline = min(deadline, fresh + 200 * MS)""",
                   """                deadline = min(deadline, fresh + 200 * MS)
                self.resume265['send'] = clock()""")
    compile(source, "<worker265>", "exec")
    return source


def job(source):
    # BOOTTIME continues to govern the window. Collect perf-counter marks
    # beside it so overlap arithmetic never mixes the two clock domains.
    for key in ("isolation_start", "isolation_end", "engine_start", "status_after"):
        at = f"            fresh88[{key!r}]=bt()"
        target = "engine_end" if key == "status_after" else key
        source = _once(source, at, at + f"\n            worker.resume265[{target!r}]=time.perf_counter_ns()")
    source = _once(source, """            revoked.set()
            rec('observation-error',reason=err(exc),""",
                   """            revoked.set()
            rec('observation-error',revoke_mono_ns=time.monotonic_ns(),reason=err(exc),""")
    if "try:worker.abort()" in source:
        source = _once(source, "            try:worker.abort()",
                       "            abort_mono_ns=time.monotonic_ns()\n            try:worker.abort()")
        source = _once(source, "rec('worker-fault',reason=err(first),",
                       "rec('worker-fault',abort_mono_ns=abort_mono_ns,reason=err(first),")
    compile(source, "<job265>", "exec")
    return source


def with_worker_pin(session, source):
    pin = sha256(source.encode()).hexdigest()
    if pin == W32:
        raise ValueError("worker not updated")
    return _once(session, f"sha(f/'release/worker25.py')=='{W32}'",
                 f"sha(f/'release/worker25.py')=='{pin}'")
