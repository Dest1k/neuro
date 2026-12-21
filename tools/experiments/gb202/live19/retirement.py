"""Four bounded inputs to a single retirement sample. No driver or site policy."""
from queue import Queue
from threading import Thread, get_ident
from time import clock_gettime_ns, monotonic_ns, pthread_getcpuclockid, thread_time_ns


class _Poll:
    """Single writer. A reader never waits for a call to return."""
    def __init__(self, action, lo, gpu=None):
        self.gpu = gpu
        self.action, self.lo, self.cpu = action, lo, thread_time_ns()
        self.clock = pthread_getcpuclockid(get_ident())
        self.state = None, None, None, 0, 0

    def call(self, name, gpu, fn, args):
        _, _, peak, wall, cpu = self.state
        start, tick = monotonic_ns(), thread_time_ns()
        self.state = None, (name, gpu, start, tick), peak, wall, cpu
        try:
            return fn(*args)
        finally:
            w, c = monotonic_ns() - start, thread_time_ns() - tick
            if not peak or w > peak[2]:
                peak = name, gpu, w, c
            self.state = None, None, peak, wall+w, cpu+c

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
        out["cycle_ns"] = (self.end or monotonic_ns()) - self.lo
        return out


class Readers:
    """Single producer, one persistent reader per device.

    Only the sampler waits for results. Its independent watchdog uses
    Cycle.snapshot() and the original full-sample deadline. No caller may
    shut down the driver while a reader is still in a call.
    """
    def __init__(self, read_card):
        self.threads = []
        self.inputs = []
        try:
            for index in range(4):
                inbox = Queue()
                worker = Thread(target=self._serve, args=(index, inbox, read_card), daemon=True)
                worker.start()
                self.inputs.append(inbox)
                self.threads.append(worker)
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _serve(index, inbox, read_card):
        while (cycle := inbox.get()) is not None:
            try:
                poll = _Poll(cycle.action, monotonic_ns(), index)
                cycle.polls[index] = poll
                try:
                    value = read_card(index, poll)
                finally:
                    poll.finish(monotonic_ns())
            except BaseException as exc:
                cycle.results.put((index, None, exc))
            else:
                cycle.results.put((index, value, None))

    def collect(self, cycle):
        if len(self.inputs) != 4 or cycle.end is not None or any(cycle.polls):
            raise RuntimeError("unexpected command")
        for inbox in self.inputs:
            inbox.put(cycle)
        values = {}
        for _ in self.inputs:
            index, value, error = cycle.results.get()
            if error is not None:
                raise error
            values[index] = value
        if set(values) != {0, 1, 2, 3}:
            raise RuntimeError("incomplete telemetry")
        return [values[i] for i in range(4)]

    def close(self):
        for inbox in self.inputs:
            inbox.put(None)
        for worker in self.threads:
            worker.join()
        self.inputs.clear()
