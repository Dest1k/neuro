"""First recorded abort for a single B/C operator process, including competing exits.

The caller still terminates immediately. No files, message formatting, retries
or extra probes in the error path. Only the integer goes to the service manager.
"""


class FirstFailure:
    # Preserve the existing direct termination codes. A secondary "latched"
    # notification must never overwrite its cause.
    _DIRECT = {
        "demand": 80, "local": 81, "board": 82, "latched": 83,
        "revoked": 84, "thermal gap": 85, "lease expired": 86,
        "phase deadline": 87, "command budget": 88, "postspawn": 89,
        "telemetry stalled": 90, "external limit": 91,
        "local entry lost": 92, "control stalled": 93,
    }
    _BOARD = {
        "query": 94, "owner": 95, "foreign context": 96,
        "foreign transition": 97, "stock context": 98,
        "contexts storage": 99, "telemetry storage": 100,
        "NVML query": 101, "thermal or VRAM": 102, "headroom": 103,
        "thermal data": 104, "thermal protection": 105,
        "lost thermal plateau": 106, "thermal gap": 85,
    }
    _IDENTITY = {
        "unexpected device": 107, "context reappeared": 108,
        "dead before pin": 109, "foreign worker": 110,
        "identity changed": 111, "pidfd failure": 112,
    }

    def __init__(self):
        self._winner = {}

    @property
    def code(self):
        return self._winner.get(0)

    def publish(self, code):
        # One CPython dict operation on exact integers. No check-then-write
        # and no application lock that a dying observer could hold.
        return self._winner.setdefault(0, code)

    def abort(self, tag):
        return self.publish(self._DIRECT.get(tag, 79))

    @staticmethod
    def _identity_error(exc, trial, message):
        if message in FirstFailure._IDENTITY:
            return FirstFailure._IDENTITY[message]
        # Identity.live checks both processes. Look only at the existing
        # exception frames, never re-open /proc or re-poll a pidfd here.
        tb = exc.__traceback__
        for _ in range(12):
            if tb is None:
                break
            frame = tb.tb_frame
            if frame.f_code.co_name == "live":
                owner = frame.f_locals.get("self")
                if owner is trial.parent:
                    base = 113
                elif owner is trial.worker and owner is not None:
                    base = 117
                else:
                    break
                if message == "lost live worker":
                    return base
                if message == "changed live identity":
                    return base + 1
                if isinstance(exc, (FileNotFoundError, ProcessLookupError)):
                    return base + 2
                return base + 3
            tb = tb.tb_next
        if isinstance(exc, (FileNotFoundError, ProcessLookupError)):
            return 121
        return 122

    def latch(self, stage, exc, trial=None):
        # Classifier failure must itself fail closed. Never stringify errors.
        code = 123
        try:
            message = (exc.args[0] if type(exc) is RuntimeError and
                       len(exc.args) == 1 and type(exc.args[0]) is str else None)
            if stage == "identity":
                code = self._identity_error(exc, trial, message)
            elif stage == "context_write":
                code = 99
            elif stage == "local":
                code = 124 if message == "local connection" else 81
            elif stage == "launch":
                code = 125
            elif stage == "sample":
                code = self._BOARD.get(message, 82)
        except BaseException:
            pass
        return self.publish(code)
