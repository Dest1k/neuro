"""One synthetic Pearl job on IPv4 loopback. Receipts are not proof verification."""

import json
from pathlib import Path
import secrets
import socket
import threading
import time

if __package__:
    from .fleet_geometry import FleetGeometry
    from .test_miner_loopback import HEADER, LIMIT
else:
    from fleet_geometry import FleetGeometry
    from test_miner_loopback import HEADER, LIMIT


NBITS = "0x1b400000"  # 0x400000 << (8 * (0x1b - 3)) == 2**214
TARGET = (1 << 214).to_bytes(32, "big").hex()
JOB = dict(job_id="bench-214", header=HEADER, target=TARGET, cert_version=3)
# miner_engine.cpp displays 2**224 / (target + 1). The alternate synthetic
# job approximates the observed 2**21 difficulty, 2048 times the stress case.
STOCK_JOB = dict(job_id="bench-203", target=f"{1 << 203:064x}", nbits="0x1a080000")
MAX_PROOFS = 2048
TIMEOUT = 120
LOOPBACK = "127.0.0.1"


class _Invalid(Exception):
    """Fixed, locally chosen status code only."""


class Peer:
    """Provide profile.json before returning. Caller launches and waits for one miner.

    Each receipt records (perf_counter_ns at complete frame reception, relative
    filename) after saving the original gzip/base64 and sending the local ACK.
    Inspect error after context exit, then independently verify every receipt.
    """

    def __init__(self, work: Path, device: int, cols=None, *, rows=None, panel_mode=None, stock_difficulty=False):
        if type(device) is not int or device < 0:
            raise ValueError("invalid device")
        self.geometry = FleetGeometry.select(panel_mode=panel_mode, rows=rows, cols=cols)
        self.work, self.device = Path(work), device
        self._stock_difficulty = stock_difficulty
        self.profile = self.work / "profile.json"
        self.receipts = []
        self.error = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._wallet = "fixture-" + secrets.token_hex(16)

    def __enter__(self):
        if self._thread.ident is not None:
            raise RuntimeError("single-use peer")
        self.work.mkdir(parents=True, exist_ok=True)
        if any(self.work.glob("test.ledger*")) or any(self.work.glob("proof-*.b64")):
            raise FileExistsError("use a fresh work directory")
        listener = self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listener.bind((LOOPBACK, 0))
            listener.listen(1)
            config = dict(pool_host=LOOPBACK, pool_port=listener.getsockname()[1], tls=False,
                          wallet=self._wallet, worker="loopback", backend="cuda", device=self.device,
                          rows=self.geometry.rows, cols=self.geometry.cols, journal="test.ledger")
            with self.profile.open("x", encoding="ascii") as profile:
                json.dump(config, profile)
            self._deadline = time.monotonic() + TIMEOUT
            self._thread.start()
        except BaseException:
            listener.close()
            raise
        return self

    def __exit__(self, *_):
        self._stop.set()
        self._thread.join(timeout=2)
        if self._thread.is_alive():
            self.error = "shutdown_timeout"

    def _remaining(self):
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError
        return left

    def _run(self):
        try:
            with self._listener as listener:
                while not self._stop.is_set():
                    listener.settimeout(min(.1, self._remaining()))
                    try:
                        conn, address = listener.accept()
                    except socket.timeout:
                        continue
                    listener.close()
                    with conn:
                        if address[0] != LOOPBACK:
                            raise _Invalid("unexpected_peer")
                        self._serve(conn)
                    return
        except _Invalid as exc:
            self.error = str(exc)
        except TimeoutError:
            self.error = "timeout"
        except OSError:
            self.error = "io_error"
        except Exception:
            self.error = "invalid_frame"

    def _serve(self, conn):
        def send(**fields):
            conn.settimeout(min(1., self._remaining()))
            conn.sendall((json.dumps(dict(jsonrpc="2.0", **fields)) + "\n").encode("ascii"))

        ids, roots, hashes = set(), set(), set()
        pending = bytearray()
        job = (dict(JOB, job_id=STOCK_JOB["job_id"], target=STOCK_JOB["target"])
               if self._stock_difficulty else JOB)
        authorized = False
        while not self._stop.is_set():
            self._remaining()
            while b"\n" not in pending:
                conn.settimeout(min(.1, self._remaining()))
                try:
                    chunk = conn.recv(65536)
                except socket.timeout:
                    if self._stop.is_set():
                        return
                    continue
                if not chunk:
                    if pending or not authorized:
                        raise _Invalid("truncated")
                    return
                pending.extend(chunk)
                if len(pending) > 2 * LIMIT:
                    raise _Invalid("oversized")
            received = time.perf_counter_ns()
            line, _, pending = pending.partition(b"\n")
            frame = json.loads(line.decode("utf-8"))
            request, params = frame["id"], frame["params"]
            method = "mining.submit" if authorized else "mining.authorize"
            if (frame.get("jsonrpc") != "2.0" or frame.get("method") != method
                    or type(request) is not int or not 1 <= request <= 2**31 - 1
                    or request in ids or not isinstance(params, dict)):
                raise _Invalid("protocol")
            ids.add(request)
            if not authorized:
                if params.get("wallet") != self._wallet or params.get("type") != "v2":
                    raise _Invalid("authorization")
                send(id=request, result=True, type="v2", error=None)
                send(method="mining.notify", params=job)
                if self._stock_difficulty:
                    with (self.work / "stock-job.json").open("x", encoding="ascii") as out:
                        json.dump(dict(job_id=job["job_id"], target=job["target"],
                                       nbits=STOCK_JOB["nbits"]), out)
                authorized = True
                continue
            if len(self.receipts) >= MAX_PROOFS:
                raise _Invalid("proof_limit")
            if params.get("job_id") != job["job_id"]:
                raise _Invalid("wrong_job")
            try:
                encoded = params["plain_proof"].encode("ascii")
                _, proof = self.geometry.decode_proof(encoded)
            except Exception:
                raise _Invalid("invalid_proof") from None
            if proof["root_a"] in roots or proof["proof_sha256"] in hashes:
                raise _Invalid("duplicate_proof")
            roots.add(proof["root_a"])
            hashes.add(proof["proof_sha256"])
            name = f"proof-{len(self.receipts) + 1}.b64"
            with (self.work / name).open("xb") as out:
                out.write(encoded)
            send(id=request, result=True, error=None)
            self.receipts.append((received, name))
