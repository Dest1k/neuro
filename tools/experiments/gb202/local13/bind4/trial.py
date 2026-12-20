"""CPU-only operator rehearsal. No transport, device access or live permit format."""
from dataclasses import dataclass
from contextlib import contextmanager
import hashlib
import json
import os
import sqlite3

MS = 1_000_000
SEC = 1000 * MS


def require(ok, why):
    if not ok:
        raise ValueError(why)


def fingerprint(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


@dataclass(frozen=True)
class Sample:
    boot_ns: int
    outside_ns: int
    binding: str
    epoch: int
    clear: bool = True
    continuous: bool = True
    observed: bool = True
    reversible: bool = True
    hardware_ok: bool = True
    demand: bool = False


@dataclass(frozen=True)
class Request:
    pair: str
    stage: str
    sample: Sample
    nonce: str


@dataclass(frozen=True)
class Release:
    attempt: str
    exit_boot: int
    clear_boot: int
    clear_external: int
    context_gone: bool
    release_observed: bool


class Trial:
    """One external ledger per CPU exercise. Receipt inputs simulate an independent
    witness. No action may be inferred from this state, including after a crash.
    """
    def __init__(self, path, pair, binding, epoch):
        require(pair.startswith('offline-') and binding and type(epoch) is int and epoch > 0, 'scope')
        self.scope = (pair, binding, epoch)
        self.path = path.resolve()
        self.pending = None
        self.edge = None
        self.creator_pid = None

    @contextmanager
    def write(self, new=False):
        if new:
            with self.path.open("xb"):
                pass
        db = sqlite3.connect(self.path.as_uri()+"?mode=rw", uri=True, isolation_level=None)
        try:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            if not new:
                require(db.execute("SELECT pair,binding,epoch FROM state").fetchone()
                        == self.scope, "foreign ledger")
            yield db
            db.commit()
        finally:
            db.close()

    def fixture(self, pair, s):
        require(pair.startswith("offline-"), "fixture only")
        self.good(s)
        require(self.scope == (pair, s.binding, s.epoch), "fixture mismatch")
        with self.write(True) as db:
            db.execute("CREATE TABLE state (pair TEXT PRIMARY KEY, binding, epoch, phase, "
                       "last_boot, last_out, hard_boot, hard_out, request, due_boot, due_out)")
            db.execute("CREATE TABLE used (stage TEXT PRIMARY KEY, nonce TEXT UNIQUE, "
                       "request TEXT UNIQUE, attempt TEXT UNIQUE, proof TEXT)")
            db.execute("INSERT INTO state VALUES(?,?,?,'T',?,?,?,?,NULL,NULL,NULL)",
                       (pair, s.binding, s.epoch, s.boot_ns, s.outside_ns,
                        s.boot_ns+30*SEC, s.outside_ns+30*SEC))
        # A reopened ledger permits inspection and revocation only. A fork
        # inherits local fields, so check the creating process as well.
        # A VM restored with its original memory still needs an external guard.
        self.creator_pid = os.getpid()

    @staticmethod
    def good(s):
        require(all(type(x) is int and x > 0 for x in (s.boot_ns, s.outside_ns, s.epoch)), "clock")
        require(all(x is True for x in (s.continuous, s.observed, s.reversible, s.hardware_ok))
                and s.demand is False, "lost protection")

    def change(self, q, sample, action, receipt=None):
        require(action in ("request", "spend", "edge", "witness", "finish", "revoke"), "unknown transition")
        result = None
        with self.write() as db:
            row = db.execute("SELECT * FROM state").fetchone()
            pair, key, epoch, phase, b, x, end_b, end_x, request, db_b, db_x = row
            if phase in ("CLOSED", "REVOKED"):
                raise ValueError("terminal")
            try:
                require(action != "revoke", "revoked")
                require(self.creator_pid == os.getpid(), "lost operator continuity")
                s = sample()  # after obtaining the exclusive write reservation
                self.good(s)
                require(q.pair == pair and q.stage in ("T", "C") and q.nonce.startswith("test-"),
                        "scope")
                require((s.binding, s.epoch) == (key, epoch), "generation")
                require(b <= s.boot_ns < end_b and x <= s.outside_ns < end_x, "expired")
                fp = fingerprint([q.pair, q.stage, q.nonce, vars(q.sample)])
                if action == "request":
                    self.good(q.sample)
                    require(phase == q.stage and q.sample.binding == key and q.sample.epoch == epoch
                            and q.sample.clear is True and s.clear is True, "order")
                    require(b <= q.sample.boot_ns <= s.boot_ns and
                            x <= q.sample.outside_ns <= s.outside_ns, "request order")
                    require(not db.execute("SELECT 1 FROM used WHERE nonce=?", (q.nonce,)).fetchone(),
                            "nonce")
                    # Start before the exchange. A slow reply cannot move the deadline.
                    db_b = min(end_b, q.sample.boot_ns+250*MS, db_b if phase == "C" else end_b)
                    db_x = min(end_x, q.sample.outside_ns+250*MS, db_x if phase == "C" else end_x)
                    require(s.boot_ns < db_b and s.outside_ns < db_x, "between stages")
                    phase = "WAIT_"+q.stage
                elif action in ("spend", "edge"):
                    prefix = "WAIT_" if action == "spend" else "SPENT_"
                    require(phase == prefix+q.stage and request == fp, "wrong reply")
                    require(s.boot_ns < db_b and s.outside_ns < db_x and s.clear is True, "late")
                    if action == "spend":
                        require(self.pending is None, "pending transition")
                        db.execute("INSERT INTO used VALUES(?,?,?,NULL,NULL)", (q.stage, q.nonce, fp))
                        phase = "SPENT_"+q.stage
                    else:
                        require(self.pending == fp, "unknown prior outcome")
                        self.pending = None
                        # Unique observation id generated only after durable consumption.
                        result = db.execute("SELECT hex(randomblob(16))").fetchone()[0]
                        cur = db.execute("UPDATE used SET attempt=? WHERE request=? AND attempt IS NULL",
                                         (result, fp))
                        require(cur.rowcount == 1, "ambiguous")
                        phase = "EDGE_"+q.stage
                        limit = db_b, db_x
                        db_b, db_x = min(end_b, s.boot_ns+7500*MS), min(end_x, s.outside_ns+7500*MS)
                elif action == "witness":
                    require(phase == "EDGE_"+q.stage and request == fp and self.edge is not None
                            and self.edge[:2] == (fp, receipt), "edge not observed")
                    require(s.boot_ns < self.edge[2] and s.outside_ns < self.edge[3]
                            and s.clear is True, "late observation")
                    self.edge = None
                    phase = "OBSERVE_"+q.stage
                else:
                    require(phase == "OBSERVE_"+q.stage and request == fp, "unconfirmed")
                    require(s.clear is True and s.boot_ns < db_b and s.outside_ns < db_x, "late exit")
                    r = receipt
                    require(isinstance(r, Release) and r.context_gone is True
                            and r.release_observed is True and
                            all(type(t) is int for t in (r.exit_boot, r.clear_boot, r.clear_external))
                            and b < r.exit_boot <= r.clear_boot <= s.boot_ns
                            and x < r.clear_external <= s.outside_ns, "missing proof")
                    cur = db.execute("UPDATE used SET proof=? WHERE request=? AND attempt=? AND proof IS NULL",
                                     (fingerprint(vars(r)), fp, r.attempt))
                    require(cur.rowcount == 1, "receipt mismatch")
                    phase = "C" if q.stage == "T" else "CLOSED"
                    db_b, db_x = r.clear_boot+5*SEC, r.clear_external+5*SEC
                db.execute("UPDATE state SET phase=?,last_boot=?,last_out=?,request=?,due_boot=?,due_out=?",
                           (phase, s.boot_ns, s.outside_ns, fp, db_b, db_x))
            except Exception as err:
                db.execute("UPDATE state SET phase='REVOKED'")
                failure = str(err)
            else:
                failure = None
        if failure is not None:
            raise ValueError(failure)
        if action == 'spend':
            self.pending = fp  # process-local, unavailable to a recovered caller
        if action == "edge":
            self.edge = (fp, result, *limit)
        return result

    def inspect(self):
        with self.write() as db:
            return (db.execute("SELECT phase FROM state").fetchone()[0],
                    tuple(v[0] for v in db.execute("SELECT stage FROM used ORDER BY rowid")))
