"""Four cards, with an optional independent memory reader per card. No driver or site policy."""
import os
from queue import Queue
from threading import Event, Lock, Thread, get_ident
from time import clock_gettime_ns, monotonic_ns, pthread_getcpuclockid, thread_time_ns


# Six slots per GPU in this order, then SM clock on GPU0 in slot 24.
SLOTS = ("MemoryInfo_v2", "Temperature", "PowerUsage", "UtilizationRates",
         "CurrentClocksThrottleReasons", "ComputeRunningProcesses_v3", "ClockInfo")


class Cancelled(Exception):
    pass


def _wait(fd):
    if fd is None:
        return None
    try:
        fields = os.pread(fd, 96, 0).split()
        if len(fields) == 3 and all(x.isdigit() for x in fields):
            return int(fields[1])
    except OSError:
        pass
    return None


class _Poll:
    """Single writer. A reader never waits for a call to return."""
    fd = None
    cycle = None
    def __init__(self, action, lo, gpu=None):
        self.gpu = gpu
        self.action, self.lo, self.cpu = action, lo, thread_time_ns()
        self.clock = pthread_getcpuclockid(get_ident())
        self.state = None, None, None, 0, 0

    def call(self, name, gpu, fn, args):
        _, _, peak, wall, cpu = self.state
        cycle = self.cycle
        if cycle is not None:
            op = SLOTS.index(name.removeprefix("nvmlDeviceGet"))
            slot = gpu * 6 + op if op < 6 else 24
            if (gpu != self.gpu or (op == 6 and gpu != 0) or
                    cycle.calls[slot][0] != -1):
                raise RuntimeError("unexpected command")
            measure = op in (0, 5)
            if measure:
                outer = monotonic_ns()
                before = _wait(self.fd)
            with cycle.gate:
                if cycle.cancel.is_set():
                    raise Cancelled
                start, tick = monotonic_ns(), thread_time_ns()
                cycle.calls[slot] = start - cycle.lo, -1
        else:
            start, tick = monotonic_ns(), thread_time_ns()
        self.state = None, (name, gpu, start, tick), peak, wall, cpu
        try:
            return fn(*args)
        finally:
            end = monotonic_ns()
            if cycle is not None:
                cycle.calls[slot] = start - cycle.lo, end - cycle.lo
            w, c = end - start, thread_time_ns() - tick
            if not peak or w > peak[2]:
                peak = name, gpu, w, c
            self.state = None, None, peak, wall+w, cpu+c
            if cycle is not None and measure:
                after = _wait(self.fd)
                span = monotonic_ns() - outer - w
                # A flat zero counter can also mean unavailable accounting.
                delay = after - before if (before is not None and after
                                            and after >= before) else -1
                cycle.waits[2 * gpu + (op == 5)] = c, delay, span

    def finish(self, hi):
        self.state = ((hi, thread_time_ns()), *self.state[1:])

    def snapshot(self):
        out = dict(action=self.action)
        if self.gpu is not None:
            out["worker_gpu"] = self.gpu
        # A fault reader can run on a different thread. Only use the sampler's clock.
        for _ in range(2):
            s = self.state
            end, active, peak, wall, cpu = s
            try:
                now, ticks = end or (monotonic_ns(), clock_gettime_ns(self.clock))
            except OSError:
                return out
            if s is self.state:
                break
        else:
            return out
        out["finished"] = int(end is not None)
        if active:
            name, gpu, start, tick = active
            w, c = now-start, ticks-tick
            out.update(current_api=name, current_gpu=gpu, current_ns=w, current_cpu_ns=c)
            wall += w
            cpu += c
        if peak:
            out.update(max_api=peak[0], max_gpu=peak[1], max_ns=peak[2], max_cpu_ns=peak[3])
        out.update(wall_ns=now-self.lo, cpu_ns=ticks-self.cpu,
                   outside_ns=now-self.lo-wall, outside_cpu_ns=ticks-self.cpu-cpu)
        return out


class Cycle:
    """One dispatch. No result or completion queue is reused across cycles."""
    def __init__(self, action, lo):
        self.lo, self.action, self.end = lo, action, None
        self.polls = [None] * 4
        self.results = Queue()
        self.gate = Lock()
        self.late = None
        self.cancel = Event()
        self.calls = [(-1, -1)] * 25
        # Memory then processes per card. No tuple until both reads finish.
        self.waits = [None] * 8

    def abort(self):
        with self.gate:
            self.cancel.set()

    def intervals(self):
        # A single writer publishes each pair. The reader copies all slots
        # without taking a worker lock. Missing starts and ends stay distinct.
        return (self.lo, *tuple(self.calls))

    def finish(self, hi):
        self.end = hi

    def snapshot(self):
        # Take the outstanding call and the longest completed call separately.
        # Each CPU and outside interval belongs to one worker. Never add
        # overlapping wall times across devices.
        samples = [p.snapshot() for p in self.polls if p is not None]
        out = dict(action=self.action)
        if samples:
            live = [s for s in samples if s.get("finished") == 0]
            key = "current_ns" if any("current_ns" in s for s in live) else "wall_ns"
            out.update(max(live or samples, key=lambda s: s.get(key, 0)))
            peak = max(samples, key=lambda s: s.get("max_ns", 0))
            out.update({k: v for k, v in peak.items() if k.startswith("max_")})
        if len(self.polls) == 8:
            out["waits"] = tuple(self.waits)
            out["intervals"] = self.intervals()
        out["cycle_ns"] = (self.end or monotonic_ns()) - self.lo
        return out


class Readers:
    """One persistent worker per card and branch. Only the producer waits."""

    def __init__(self, read_card, memory=None, fail=None):
        self.threads, self.inputs = [], []
        self.fail = fail
        self.count = 8 if memory else 4
        try:
            for index in range(self.count):
                inbox = Queue()
                fn = read_card if index < 4 else memory
                worker = Thread(target=self._serve, args=(index, inbox, fn), daemon=True)
                worker.start()
                self.inputs.append(inbox)
                self.threads.append(worker)
        except BaseException:
            self.close()
            raise

    def _serve(self, index, inbox, read):
        fd = None
        try:
            if self.count == 8:
                try:
                    fd = os.open("/proc/thread-self/schedstat", os.O_RDONLY | os.O_CLOEXEC)
                except OSError:
                    pass
            self._read_loop(index, inbox, read, fd)
        finally:
            if fd is not None:
                os.close(fd)

    def _read_loop(self, index, inbox, read, fd):
        gpu = index % 4
        while (cycle := inbox.get()) is not None:
            value = error = None
            try:
                poll = _Poll(cycle.action, monotonic_ns(), gpu)
                cycle.polls[index] = poll
                if self.count == 8:
                    poll.cycle = cycle
                    poll.fd = fd
                try:
                    value = read(gpu, poll)
                finally:
                    poll.finish(monotonic_ns())
            except Cancelled:
                cycle.abort()
            except BaseException as exc:
                error = exc
                if cycle.cancel.is_set():
                    if cycle.late is None:
                        cycle.late = exc
                elif self.fail:
                    self.fail(exc)
                else:
                    cycle.abort()
            finally:
                cycle.results.put((index, value, error))

    def collect(self, cycle):
        if len(self.inputs) != self.count or cycle.end is not None or any(cycle.polls):
            raise RuntimeError("unexpected command")
        cycle.polls = [None] * self.count
        for inbox in self.inputs:
            inbox.put(cycle)
        values, errors = {}, []
        for _ in self.inputs:
            index, value, error = cycle.results.get()
            if error is not None:
                errors.append(error)
            values[index] = value
        if set(values) != set(range(self.count)):
            raise RuntimeError("incomplete telemetry")
        if self.count == 4:
            if errors:
                raise errors[0]
            return [values[i] for i in range(4)]
        if cycle.cancel.is_set():
            return None
        if errors or any(a < 0 or b < a for a, b in cycle.calls):
            raise RuntimeError("incomplete telemetry")
        return [((values[4+i], *values[i][0]), values[i][1]) for i in range(4)]

    def close(self):
        for inbox in self.inputs:
            inbox.put(None)
        for worker in self.threads:
            worker.join()
        self.inputs.clear()
