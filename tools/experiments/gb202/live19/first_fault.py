"""One monitor instance per run. Capture a bounded first fault without driver I/O."""
from threading import Lock


_CODES = frozenset({
    "device count", "device handle", "memory query", "process count",
    "slow NVML", "telemetry gap", "incomplete telemetry", "thermal", "VRAM",
    "telemetry values", "compute owner", "foreign or returned compute context",
    "stock context missing", "lost plateau", "no fresh plateau", "hold order",
    "missing retirement", "unexpected command", "stale or inactive sampler",
    "retirement finished", "NVML startup timeout", "NVML transition timeout", "NVML shutdown timeout",
    "direct check before body", "unverified application barrier",
})
_APIS = frozenset({
    "nvmlInit_v2", "nvmlShutdown", "nvmlDeviceGetCount_v2",
    "nvmlDeviceGetHandleByIndex_v2", "nvmlDeviceGetMemoryInfo", "nvmlDeviceGetMemoryInfo_v2",
    "nvmlDeviceGetTemperature", "nvmlDeviceGetPowerUsage",
    "nvmlDeviceGetUtilizationRates", "nvmlDeviceGetCurrentClocksThrottleReasons",
    "nvmlDeviceGetComputeRunningProcesses_v3", "nvmlDeviceGetClockInfo",
})
_PHASES = frozenset({"stock", "retiring", "held", "trial"})
_ACTIONS = frozenset({"sample", "retiring", "held", "begin", "stop"})
_LIMITS = {"gpu": 3, "rc": 2**31 - 1, "age_ns": 2**63 - 1,
           "gap_ns": 2**63 - 1, "limit_ns": 2**63 - 1, "samples": 2**63 - 1}
_LIMITS.update(current_gpu=3, max_gpu=3, worker_gpu=3, finished=1)
_LIMITS.update(dict.fromkeys(("wall_ns", "cpu_ns", "outside_ns", "outside_cpu_ns",
                              "cycle_ns", "current_ns", "current_cpu_ns", "max_ns", "max_cpu_ns"), 2**63-1))


def _label(value, allowed):
    return value if type(value) is str and value in allowed else "other"


class Fault(RuntimeError):
    """The existing error writer copies mismatch, never a free-form exception."""
    def __init__(self, record):
        super().__init__("telemetry stopped")
        self.mismatch = record


class FirstFault:
    def __init__(self):
        self._lock = Lock()
        self._records = []

    def record(self, reason, phase, **values):
        # No formatting of user data, stack arguments or arbitrary exceptions.
        if isinstance(reason, BaseException):
            reason = reason.args[0] if reason.args else None
        api = _label(reason, _APIS)
        row = dict(phase=_label(phase, _PHASES), code=_label(reason, _CODES))
        if api != "other":
            row.update(code="NVML", api=api)
        for key in ("current_api", "max_api", "action"):
            if key in values:
                row[key] = _label(values[key], _ACTIONS if key == "action" else _APIS)
        for key, maximum in _LIMITS.items():
            value = values.get(key)
            if type(value) is int and 0 <= value <= maximum:
                row[key] = value
        data = values.get("intervals")
        if (type(data) is tuple and len(data) == 26 and
                type(data[0]) is int and 0 <= data[0] < 2**63 and
                all(type(p) is tuple and len(p) == 2 and
                    all(type(t) is int and -1 <= t < 2**63 for t in p) and
                    (p[1] == -1 or 0 <= p[0] <= p[1]) for p in data[1:])):
            row["intervals"] = data
            waits = values.get("waits")
            if (type(waits) is tuple and len(waits) == 8 and
                    all(p is None or (type(p) is tuple and len(p) == 3 and
                        all(type(t) is int and -1 <= t < 2**63 for t in p) and
                        min(p[0], p[2]) >= 0 and data[1 + 6*(i//2) + 5*(i%2)][1] >= 0)
                        for i, p in enumerate(waits))):
                row["waits"] = waits
        with self._lock:
            if len(self._records) < 3 and row not in self._records:
                self._records.append(row)

    def check(self):
        with self._lock:
            if not self._records:
                return
            first, *later = [r.copy() for r in self._records]
        raise Fault(dict(first=first, later=later))
