"""Join the read-only stock primitives to an existing one-use operator.

No executable entry point. The caller must supply a fresh operation with
its independent resident. Never import or execute a historical job here.
"""
from .stock import Returned, require, run


class StockC:
    def __init__(self, window, job, status420, binding):
        require(__debug__, "stock primitives require assertions")
        self.job, self.status, self.bound = job, status420, binding
        # The resident has exclusive custody of these effects and its own
        # deadline. No fallback implementation in the calibration process.
        self.claim = window.claim
        self.guard_ready = window.guard_ready
        self.isolate = window.isolate
        self.covered = window.covered
        self.protected = window.protected
        self.hold_stock = window.hold_stock
        self.withdrawn = window.withdrawn
        self.record = window.record
        self.finish = window.finish
        self.retired = window.retired
        self.binding_ok(binding)
        self.initial = True
        e = job.expected
        f = e["floor"]
        require(f["open"] is True and f.get("interval") is None
                and f.get("pid", e["PROXY"]) == e["PROXY"]
                and f.get("generation", e["APPGEN"]) == e["APPGEN"]
                and f["admitted"] == f["active"]+f["completed"]+f["unknown"]+f.get("cancelled", 0)
                and binding.cancelled == ((f["cancelled"], f["cancelled_slot"])
                                           if "cancelled" in f else ()), "unbound reference")
        if f["unknown"] or e["reconciled"] is not None:
            require(e["reconciled"] == (*binding.gateway[:2], *binding.history),
                    "unreconciled prior outcome")

    def binding_ok(self, bound):
        j = self.job
        e = j.expected
        require(bound == self.bound and bound.devices == tuple(e["physical_uuids"])
                and bound.inference == tuple(j.RANKS19)
                and bound.gateway == (e["PROXY"], e["APPGEN"], e["floor"]["revision"])
                and bound.history == (e["floor"]["at"], e["floor"]["unknown"])
                and j.birth19(e["PROXY"]) == e["gateway_birth"] and len(j.BIRTHS19) == 4
                and all(j.birth19(p) == t for p, t in zip(j.RANKS19, j.BIRTHS19, strict=True)),
                "stock identity changed")

    def read(self):
        row, start, end = self.status.read3(*self.bound.gateway[:2])
        if self.initial:
            f = self.job.expected["floor"]
            require(f["at"] < start and all(row[k] >= f[k] for k in
                    ("admitted", "completed", "refused")), "old registry or regression")
            self.initial = False
        return row, start, end

    def quiet(self, bound, *, held):
        self.binding_ok(bound)
        j = self.job
        if not (self.covered(bound) is True and j.safe_status(j.ac.status(), held, True) is True):
            return False
        if not held:
            j.clear26(j.demand(covered=True), covered=True)
        return j.safe_status(j.ac.status(), held, True) is True and self.protected(bound) is True

    def metrics(self, bound):
        require(bound == self.bound and self.protected(bound) is True, "lost coverage")
        return self.job.metrics26()

    def restored(self, bound):
        # Consume the independent verifier's result. Reading an old success,
        # clearing a marker or sending another request is never recovery.
        self.binding_ok(bound)
        j = self.job
        require(self.retired(bound) is True and j.clean() is True and j.have("restored"),
                "unconfirmed worker retirement or access")
        r = j.readrec("restored")
        closed = j.have("marker-installed")
        # A missing receipt is insufficient. Verify both observations
        # across the resident's service checks for the same activation.
        for point in (r["before"], r["gate"]):
            require(point["interval"] is None and (point["pid"], point["generation"])
                    == bound.gateway[:2] and point["revision"] == bound.gateway[2] + 2*int(closed),
                    "unknown closure")
        require(type(r["stock_contexts"]) is int and r["stock_contexts"] in (0, 4)
                and (r["stock_contexts"] == 4 or r["stock_mode"] == "delegated")
                and j.birth19(r["stock"]) == r["birth"]
                and j.guard_data() == j.expected["protection"], "unverified stock layout")
        return Returned(bound, True, True, tuple(j.RANKS19), r["stock_mode"], True,
                        r["before"], tuple(r["http"]), closed)


def calibrate(window, job, status420, kit, binding):
    return run(StockC(window, job, status420, binding), kit, binding)
