"""LIVE19 BASE1. Read-only compute telemetry for one stock -> solo window.

The caller verifies process births, device binding, hold acknowledgement,
isolation, watchdog and recovery. Call check() continually and stop() before
releasing the hold. A fault is terminal. Importing does not load NVML.
"""
import ctypes as C
from first_fault import FirstFault
from queue import Empty, Queue
from threading import Event, Lock, Thread
from time import monotonic_ns
from retirement import Cycle, Readers, _Poll

GAP = 250_000_000
PLATEAU = 1_000_000_000


def _need(condition, reason, **details):
    if not condition:
        problem = RuntimeError(reason)
        problem.details = details
        raise problem


class _Mem(C.Structure):
    _fields_ = [(name, C.c_uint64) for name in ("total", "free", "used")]


class _Mem2(C.Structure):
    _fields_ = [("version", C.c_uint)] + [(n, C.c_uint64)
                for n in ("total", "reserved", "free", "used")]


class _Info(C.Structure):
    _fields_ = [("pid", C.c_uint), ("used", C.c_uint64),
                ("instance", C.c_uint), ("compute", C.c_uint)]


class _Util(C.Structure):
    _fields_ = [("gpu", C.c_uint), ("memory", C.c_uint)]


class _NV:
    poll = readers = None

    def __init__(self, fail):
        self.fail = fail
        self.index = None
        self.lib = C.CDLL("libnvidia-ml.so.1")
        self._get("nvmlInit_v2")
        try:
            count = C.c_uint()
            self._get("nvmlDeviceGetCount_v2", C.byref(count))
            _need(count.value == 4, "device count")
            self.devices = []
            for i in range(4):
                self.index = i
                dev = C.c_void_p()
                self._get("nvmlDeviceGetHandleByIndex_v2", i, C.byref(dev))
                _need(dev.value and all(dev.value != d.value for d in self.devices), "device handle")
                self.devices.append(dev)
            self.readers = Readers(self._card, self._memory, fail)
        except BaseException as exc:
            self.fail(exc)
            self.close()
            raise

    def _get(self, name, *args):
        fn = getattr(self.lib, name)
        rc = fn(*args) if self.poll is None else self.poll.call(name, self.index, fn, args)
        _need(rc == 0, name, rc=rc, gpu=self.index)

    def _memory(self, index, poll):
        version = (2 << 24) | C.sizeof(_Mem2)
        _need(C.sizeof(_Mem2) == 40 and _Mem2.free.offset == 24, "memory query", gpu=index)
        m = _Mem2(version=version)
        name = "nvmlDeviceGetMemoryInfo_v2"
        rc = poll.call(name, index, getattr(self.lib, name), (self.devices[index], C.byref(m)))
        _need(rc == 0, name, rc=rc, gpu=index)
        _need(m.version == version and m.total == m.free + m.used + m.reserved
              and 0 < m.reserved < m.total and max(m.used, m.free) <= m.total,
              "memory query", gpu=index)
        return m.free >> 20

    def _card(self, index, poll):
        dev = self.devices[index]

        def read(name, *args):
            rc = poll.call(name, index, getattr(self.lib, name), (dev, *args))
            _need(rc == 0, name, rc=rc, gpu=index)

        m, u, temp, power, flags = _Mem(), _Util(), C.c_uint(), C.c_uint(), C.c_uint64()
        split = isinstance(self.poll, Cycle)
        if not split:
            read("nvmlDeviceGetMemoryInfo", C.byref(m))
            _need(0 < m.total and max(m.used, m.free) <= m.total, "memory query", gpu=index)
        read("nvmlDeviceGetTemperature", 0, C.byref(temp))
        read("nvmlDeviceGetPowerUsage", C.byref(power))
        read("nvmlDeviceGetUtilizationRates", C.byref(u))
        read("nvmlDeviceGetCurrentClocksThrottleReasons", C.byref(flags))
        buf, count = (_Info * 12)(), C.c_uint(12)
        read("nvmlDeviceGetComputeRunningProcesses_v3", C.byref(count), buf)
        _need(count.value <= len(buf), "process count", gpu=index)
        card = (temp.value, flags.value & 96,
                tuple(p.pid for p in buf[:count.value]), power.value, u.gpu)
        sm = C.c_uint()
        if index == 0 and isinstance(self.poll, Cycle):
            read("nvmlDeviceGetClockInfo", 1, C.byref(sm))
        return card if split else (m.free >> 20, *card), sm.value

    def sample(self):
        if isinstance(self.poll, Cycle):
            results = self.readers.collect(self.poll)
            if results is None:
                return None, None
            return [r[0] for r in results], results[0][1]
        cards = [self._card(i, self.poll)[0] for i in range(4)]
        self.index = 0
        sm = C.c_uint()
        self._get("nvmlDeviceGetClockInfo", self.devices[0], 1, C.byref(sm))
        return cards, sm.value

    def close(self):
        if self.readers:
            self.readers.close()
        self.index = None
        self._get("nvmlShutdown")


class _Trace:
    def __init__(self, stock_pid, ranks):
        _need(type(stock_pid) is int and stock_pid == 101, "stock binding")
        _need(type(ranks) in (tuple, list) and all(type(p) is int for p in ranks)
              and tuple(ranks) == (201, 202, 203, 204), "rank binding")
        self.stock, self.ranks = stock_pid, tuple(ranks)
        self.mode = "stock"
        self.last = self.end = self.since = None
        self.ready = False
        self.gone = set()
        self.data = dict(count=0, peak=[0]*4, min_free=[2**64]*4, sm_mhz=[2**32, 0],
                         max_gap_ns=0, phases={}, plateau_ns=0)

    def observe(self, action, lo, hi, cards, sm):
        _need(0 < lo <= hi and hi - lo <= GAP, "slow NVML", gap_ns=hi-lo)
        d = self.data
        if self.last is not None:
            _need(lo > self.end and hi - self.last <= GAP, "telemetry gap", gap_ns=hi-self.last)
            d["max_gap_ns"] = max(d["max_gap_ns"], hi - self.last)
        mode = self.mode
        if action == "retiring":
            _need(mode == "stock", "hold order")
            d["prehold_ns"] = lo
        elif action == "held":
            _need(mode == "retiring", "missing retirement")
            mode = "held"
            d["held_ns"] = lo
        elif action == "begin":
            _need(mode == "held" and self.ready, "no fresh plateau")
        else:
            _need(action in ("sample", "stop"), "unexpected command")
        try:
            self._validate(mode, action, lo, hi, cards, sm)
        except RuntimeError as exc:
            # The held limits apply before the transition commits.
            exc.checked_phase = mode
            raise

    def _validate(self, mode, action, lo, hi, cards, sm):
        d = self.data
        _need(len(cards) == 4 and sm > 0, "incomplete telemetry")
        floor = {"stock": 512, "retiring": 512, "held": 2048, "trial": 4096}[mode]
        cool = True
        for i, (free, temp, flags, pids, mw, util) in enumerate(cards):
            _need(0 < temp < 92 and not flags and (mode != "stock" or temp <= 90), "thermal", gpu=i)
            _need(free >= floor, "VRAM", gpu=i)
            _need(0 <= util <= 100 and mw >= 0, "telemetry values", gpu=i)
            _need(len(pids) in (1, 2) and pids.count(self.ranks[i]) == 1, "compute owner", gpu=i)
            if len(pids) == 2:
                _need(mode in ("stock", "retiring") and i not in self.gone
                      and self.stock in pids, "foreign or returned compute context", gpu=i)
            else:
                _need(mode != "stock", "stock context missing", gpu=i)
                self.gone.add(i)
            cool &= temp <= 75 and free >= 4096
            d["peak"][i] = max(d["peak"][i], temp)
            d["min_free"][i] = min(d["min_free"][i], free)
        if mode == "held":
            if not cool:
                _need(not self.ready, "lost plateau")
                self.since = None
            elif self.since is None:
                self.since = hi
            elif lo - self.since >= PLATEAU:
                self.ready = True
                d["plateau_ns"] = lo - self.since
        if action == "begin":
            _need(self.ready and cool, "lost plateau")
            d["begin_ns"] = hi
        stats = d["phases"].setdefault(mode, dict(count=0, peak=0, min_free=2**64,
                                                  max_mw=0, max_util=0, start_ns=lo))
        stats.update(count=stats["count"] + 1, end_ns=hi,
                     peak=max(stats["peak"], *(c[1] for c in cards)),
                     min_free=min(stats["min_free"], *(c[0] for c in cards)),
                     max_mw=max(stats["max_mw"], *(c[4] for c in cards)),
                     max_util=max(stats["max_util"], *(c[5] for c in cards)))
        d["sm_mhz"] = [min(d["sm_mhz"][0], sm), max(d["sm_mhz"][1], sm)]
        d["count"] += 1
        self.last, self.end = lo, hi
        self.mode = {"retiring": "retiring", "begin": "trial"}.get(action, mode)


class Monitor:
    """One sampler owns the four device readers. check() never waits on the driver."""
    def __init__(self, stock_pid, ranks):
        self._trace = _Trace(stock_pid, ranks)
        self._lock = Lock()
        self._commands = Queue()
        self._ack = Event()
        self._failed = Event()
        self._record_lock = Lock()
        self._faults = FirstFault()
        self._poll = None
        self._thread = Thread(target=self._run, daemon=True)
        self._closed = False

    def _fail(self, reason):
        with self._record_lock:
            self._record(reason)

    def _record(self, reason):
        t = self._trace.last
        age = None if t is None else monotonic_ns() - t
        details = None
        phase = self._trace.mode
        if type(reason) is RuntimeError:
            details = getattr(reason, 'details', None)
            phase = getattr(reason, 'checked_phase', phase)
        poll = self._poll
        if isinstance(poll, Cycle):
            poll.abort()
        self._faults.record(reason, phase, samples=self._trace.data["count"],
                            age_ns=age, limit_ns=GAP, **(details or {}),
                            **(poll.snapshot() if poll else {}))
        self._failed.set()
        if isinstance(poll, Cycle) and poll.end is None:
            self._ack.set()

    def _run(self):
        try:
            nv = _NV(self._fail)
            try:
                action = "sample"
                while not self._failed.is_set():
                    with self._record_lock:
                        if self._failed.is_set():
                            break
                        lo = monotonic_ns()
                        group = action == "retiring" or self._trace.mode == "retiring"
                        nv.poll = self._poll = (Cycle if group else _Poll)(action, lo)
                    try:
                        cards, sm = nv.sample()
                    finally:
                        hi = monotonic_ns()
                        self._poll.finish(hi)
                        nv.poll = None
                    # Never commit even a complete fresh cycle after a watchdog failure.
                    # A late cycle still reports the offending interval as a later fault.
                    if self._failed.is_set() or (group and self._poll.cancel.is_set()):
                        if group and self._poll.late is not None:
                            self._fail(self._poll.late)
                        _need(hi - lo <= GAP, "slow NVML", gap_ns=hi-lo)
                        if self._trace.last is not None:
                            _need(hi - self._trace.last <= GAP, "telemetry gap", gap_ns=hi-self._trace.last)
                        if group:
                            self._fail("retirement finished")
                        break
                    with self._record_lock:
                        if self._failed.is_set():
                            self._record("retirement finished")
                            break
                        self._trace.observe(action, lo, hi, cards, sm)
                    if group and hi - lo > self._trace.data.get("split_ns", 0):
                        self._trace.data.update(split_ns=hi-lo, intervals=self._poll.intervals())
                    if action == "stop":
                        break
                    if action != "sample" or self._trace.data["count"] == 1:
                        self._ack.set()
                    delay = {"stock": .097, "retiring": .055, "held": .055, "trial": .019}
                    try:
                        action = self._commands.get(timeout=delay[self._trace.mode])
                    except Empty:
                        action = "sample"
            except BaseException as exc:
                self._fail(exc)
            finally:
                with self._record_lock:
                    self._poll = None
                nv.close()
        except BaseException as exc:
            self._fail(exc)
        finally:
            self._ack.set()

    def check(self):
        t = self._trace.last
        if (self._closed or not self._thread.is_alive() or t is None
                or not 0 <= monotonic_ns() - t <= GAP):
            if not self._failed.is_set():
                self._fail("stale or inactive sampler")
        self._faults.check()
        return True

    def start(self):
        with self._lock:
            _need(self._thread.ident is None and not self._closed and not self._failed.is_set(),
                  "monitor already used")
            self._thread.start()
            if not self._ack.wait(.85):
                self._fail("NVML startup timeout")
            return self.check()

    def _command(self, action):
        with self._lock:
            self.check()
            self._ack.clear()
            self._commands.put(action)
            if not self._ack.wait(.25):
                self._fail("NVML transition timeout")
            return self.check()

    def retiring(self):
        return self._command("retiring")

    def held(self):
        return self._command("held")

    def cool(self):
        self.check()
        return self._trace.mode == "held" and self._trace.ready

    def begin(self):
        return self._command("begin")

    def stop(self):
        with self._lock:
            _need(not self._closed and self._thread.ident is not None, "monitor not running")
            self._closed = True
            self._commands.put("stop")
            self._thread.join(.25)
            if self._thread.is_alive():
                self._fail("NVML shutdown timeout")
            self._faults.check()
            return dict(self._trace.data, ok=True)
